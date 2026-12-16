"""Kedro datasets of a production pipeline: lazy handles, never materialised tables.

The catalog never loads a whole DuckLake table in memory: the steps upsert
incremental batches (one context, one edition), which a "one ``save`` = one
complete DataFrame" dataset cannot express, and large source volumes forbid a
full read. A dataset therefore hands out a **handle**:

* :class:`DuckLakeTableDataset` — a lazy
  :class:`~armature.ducklake.DuckLakeTable` (location and credentials,
  no connection); ``save`` takes the handle back, after checking it designates
  the same table, and refuses a DataFrame, so that every write goes through the
  explicit upsert of the node;
* :class:`FreshnessRegistryDataset` — a
  :class:`~armature.freshness.FreshnessRegistry` split into JSON
  fragments; ``save`` writes the modified fragments only;
* :class:`ServingCatalogDataset` — a
  :class:`~armature.serving.ServingCatalog` (serving catalog written,
  source catalogs attached read-only).

Nodes receive handles and return them: Kedro infers the DAG from these
inputs / outputs, kedro-viz draws the lineage, and argo-kedro derives the task
dependencies (a handle reloads identically in another pod). No dataset opens a
connection when it is instantiated, so the catalog can be built without any
secret (documentation build, configuration checks).

The DuckLake datasets need the ``ducklake`` extra as soon as their handle opens a
connection, not before. Two datasets have a module of their own and are also
reachable here, under the name the catalogs have always used:
:class:`~armature.kedro.registry_dataset.FreshnessRegistryDataset`, which needs
no extra, and :class:`~armature.kedro.client_dataset.ClientFactoryDataset`, which
needs the ``downloads`` extra and is resolved on first use.
"""
# Importation des modules
# Modules de base
from importlib import import_module
from typing import TYPE_CHECKING, Any, Dict, Mapping, Optional

# Kedro
from kedro.io import AbstractDataset, DatasetError

# Modules internes
from armature.ducklake import (
    DuckLakeLocation,
    DuckLakeTable,
    FileConnectorFactory,
    connector_factory_for,
)
from armature.kedro.config_check import ExpectedServing
# Registres de fraîcheur : dataset du cœur, réexporté
from armature.kedro.registry_dataset import FreshnessRegistryDataset, s3_storage_options, template_fields
from armature.serving import ServingCatalog

if TYPE_CHECKING:
    from armature.kedro.client_dataset import ClientFactoryDataset

# Éléments d'intérêt du module
__all__ = [
    "ClientFactoryDataset",
    "DuckLakeCatalogs",
    "DuckLakeCatalogsDataset",
    "DuckLakeTableDataset",
    "FreshnessRegistryDataset",
    "ServingCatalogDataset",
    "s3_storage_options",
    "template_fields",
]


# Fonction de résolution différée du dataset des clients d'API
def __getattr__(name: str) -> Any:
    """Resolve ``ClientFactoryDataset`` on first use (extra ``downloads``).

    Args:
        name: Attribute name.

    Returns:
        The attribute.

    Raises:
        AttributeError: If the module has no such attribute.
        ImportError: If the ``downloads`` extra is not installed.
    """
    if name == "ClientFactoryDataset":
        return import_module("armature.kedro.client_dataset").ClientFactoryDataset
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# Fonction de séparation des identifiants composés d'un catalogue DuckLake
def _ducklake_credentials(
    credentials: Optional[Mapping[str, Any]],
) -> tuple[Dict[str, Any], Dict[str, Any]]:
    """Split the ``ducklake`` credentials entry into its PostgreSQL and S3 parts.

    Args:
        credentials: ``{"postgres": {...}, "s3": {...}}`` (``credentials.yml``
            entry ``ducklake``), or ``None``.

    Returns:
        Tuple ``(pg, s3)``, empty mappings when absent (the error is then raised
        at the first connection, never at instantiation).
    """
    credentials = credentials or {}
    return dict(credentials.get("postgres") or {}), dict(credentials.get("s3") or {})


# Fonction de construction d'un emplacement depuis la configuration du catalogue
def _location(location: Mapping[str, Any]) -> DuckLakeLocation:
    """Build a :class:`DuckLakeLocation` from a catalog ``location`` mapping.

    Raises:
        DatasetError: If a mandatory field is missing or unknown.
    """
    try:
        return DuckLakeLocation(**dict(location))
    except TypeError as exc:
        raise DatasetError(
            f"Invalid DuckLake location {dict(location)}: expected dbname, catalog_alias, "
            f"schema, bucket, data_path (and optionally table) ({exc})"
        ) from exc


# Poignée de table DuckLake
class DuckLakeTableDataset(AbstractDataset[DuckLakeTable, DuckLakeTable]):
    """Dataset whose data is a lazy handle on one DuckLake fact table.

    Args:
        location: Catalog identity and data path of the table (``dbname``,
            ``catalog_alias``, ``schema`` — sanitised as written by the
            pipeline —, ``bucket``, ``data_path``, optional ``table``).
        credentials: ``ducklake`` entry of ``credentials.yml``
            (``{"postgres": {...}, "s3": {...}}``, or ``{"file_root": ...}`` for
            local file catalogs).
        metadata: Free metadata, ignored by Kedro (kedro-viz displays it).

    Examples:
        >>> dataset = DuckLakeTableDataset(location={
        ...     "dbname": "sources", "catalog_alias": "sources", "schema": "S_ANNUAL",
        ...     "bucket": "b", "data_path": "project/datasets/sources"})
        >>> dataset.load().qualified_name
        '"sources"."S_ANNUAL"."fact_table"'
    """

    def __init__(
        self,
        *,
        location: Mapping[str, Any],
        credentials: Optional[Mapping[str, Any]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        # Aucune connexion ici : le catalogue s'instancie sans secrets
        self._location = _location(location)
        self._pg, self._s3 = _ducklake_credentials(credentials)
        self._factory = connector_factory_for(credentials)
        self.metadata = metadata

    # Propriété : emplacement de la table
    @property
    def location(self) -> DuckLakeLocation:
        """Location of the table designated by the dataset."""
        return self._location

    # Désignation comparée aux attendus du projet
    def designation(self) -> DuckLakeLocation:
        """Return what the dataset designates, for the checks of the catalog.

        Returns:
            The location of the table.
        """
        return self._location

    # Chargement : poignée paresseuse
    def load(self) -> DuckLakeTable:
        """Return a lazy handle on the table (no connection opened).

        Returns:
            The handle; its first real operation checks the credentials.
        """
        return DuckLakeTable.lazy(
            self._location, self._pg, self._s3, connector_factory=self._factory
        )

    # Sauvegarde : vérification d'identité de la poignée
    def save(self, data: DuckLakeTable) -> None:
        """Accept back the handle the node wrote through.

        Nothing is written: the node already upserted its batches through the
        handle, which it returns only to materialise the lineage.

        Args:
            data: The handle returned by the node.

        Raises:
            DatasetError: If ``data`` is a DataFrame (or any non-handle), or a
                handle on another table.
        """
        if not isinstance(data, DuckLakeTable):
            raise DatasetError(
                f"DuckLakeTableDataset '{self._location.schema}' refuses a "
                f"{type(data).__name__}: write through the handle (upsert in the node) "
                "and return the handle itself"
            )
        if data.location != self._location:
            raise DatasetError(
                f"Handle on {data.location} returned for the dataset of {self._location}"
            )

    # Description du dataset (sans identifiants)
    def _describe(self) -> Dict[str, Any]:
        """Describe the dataset (location only, never the credentials)."""
        return {
            "dbname": self._location.dbname,
            "catalog_alias": self._location.catalog_alias,
            "schema": self._location.schema,
            "table": self._location.table,
            "data_url": self._location.data_url,
        }


# Catalogue de restitution
class ServingCatalogDataset(AbstractDataset[ServingCatalog, ServingCatalog]):
    """Dataset whose data is the handle on the DuckLake ``serving`` catalog.

    The handle attaches the serving catalog (written) and the source catalogs
    (read-only) only when a session is opened; the whole publication is then
    written in a single transaction.

    Args:
        location: Serving catalog (``dbname``, ``catalog_alias``, ``schema``
            — ``dashboard``, ``demo_dashboard`` in demo —, ``bucket``,
            ``data_path``).
        sources: Source catalogs attached read-only, by alias
            (``{alias: location mapping}``).
        credentials: ``ducklake`` entry of ``credentials.yml``.
        metadata: Free metadata, ignored by Kedro.

    Examples:
        >>> loc = {"dbname": "serving", "catalog_alias": "serving", "schema": "dashboard",
        ...        "bucket": "b", "data_path": "project/datasets/serving/"}
        >>> ServingCatalogDataset(location=loc, sources={}).load().schema
        'serving."dashboard"'
    """

    def __init__(
        self,
        *,
        location: Mapping[str, Any],
        sources: Optional[Mapping[str, Mapping[str, Any]]] = None,
        credentials: Optional[Mapping[str, Any]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        self._location = _location(location)
        self._sources = {alias: _location(source) for alias, source in (sources or {}).items()}
        self._pg, self._s3 = _ducklake_credentials(credentials)
        self._factory = connector_factory_for(credentials)
        self.metadata = metadata

    # Désignation comparée aux attendus du projet
    def designation(self) -> ExpectedServing:
        """Return what the dataset designates, for the checks of the catalog.

        Returns:
            The serving location and its source catalogs.
        """
        return ExpectedServing(self._location, dict(self._sources))

    # Chargement : poignée sans connexion
    def load(self) -> ServingCatalog:
        """Return the handle on the serving catalog (no connection opened)."""
        return ServingCatalog(
            self._location,
            self._pg,
            self._s3,
            dict(self._sources),
            connector_factory=self._factory,
        )

    # Sauvegarde : vérification d'identité
    def save(self, data: ServingCatalog) -> None:
        """Accept back the handle the node published through.

        Args:
            data: The handle returned by the node.

        Raises:
            DatasetError: If ``data`` is not a serving handle, or targets another
                catalog or schema.
        """
        if not isinstance(data, ServingCatalog):
            raise DatasetError(
                f"ServingCatalogDataset expects a ServingCatalog, got {type(data).__name__}"
            )
        if data.location != self._location:
            raise DatasetError(
                f"Serving handle on {data.location} returned for the dataset of {self._location}"
            )

    # Description du dataset (sans identifiants)
    def _describe(self) -> Dict[str, Any]:
        """Describe the dataset (serving location and source aliases)."""
        return {
            "dbname": self._location.dbname,
            "schema": self._location.schema,
            "data_url": self._location.data_url,
            "sources": sorted(self._sources),
        }


# Fabrique des poignées écrites par les nœuds
class DuckLakeCatalogs:
    """Factory of the handles a node writes through (its output tables, the serving catalog).

    A Kedro node cannot receive a dataset it also outputs: the handle of a table
    it writes is therefore built by the node itself, from the location its
    parameters designate, with the credentials and connector factory held
    here (the very ones of the table datasets). The output dataset then checks
    that the handle returned designates its own table.

    Args:
        pg: PostgreSQL credentials.
        s3: S3 credentials.
        connector_factory: Factory of unconnected connectors.

    Examples:
        >>> catalogs = DuckLakeCatalogsDataset().load()
        >>> catalogs.table(DuckLakeLocation(dbname="d", catalog_alias="d", schema="s",
        ...     bucket="b", data_path="p")).qualified_name
        '"d"."s"."fact_table"'
    """

    def __init__(
        self,
        pg: Mapping[str, Any],
        s3: Mapping[str, Any],
        connector_factory: Any,
    ) -> None:
        self.pg = dict(pg)
        self.s3 = dict(s3)
        self.connector_factory = connector_factory

    # Poignée paresseuse d'une table
    def table(self, location: DuckLakeLocation) -> DuckLakeTable:
        """Return a lazy handle on the table at ``location`` (no connection opened).

        Args:
            location: Catalog identity, schema and data path of the table.

        Returns:
            The handle.
        """
        return DuckLakeTable.lazy(location, self.pg, self.s3, connector_factory=self.connector_factory)

    # Connecteur non connecté d'un catalogue
    def connector(self, location: DuckLakeLocation, *, create_db_if_missing: bool = False) -> Any:
        """Return the unconnected connector of the catalog at ``location``.

        Used by the maintenance, which works on a whole catalog rather than on
        one fact table. The catalog database is never created: maintaining a
        catalog that does not exist is an error, not a reason to create it.

        Args:
            location: Catalog identity and data path (the schema is the one the
                connection is positioned on).
            create_db_if_missing: Whether the catalog database is created when
                absent.

        Returns:
            The connector; its ``connect()`` opens a connection.
        """
        return self.connector_factory(
            location, self.pg, self.s3, create_db_if_missing=create_db_if_missing
        )

    # Propriété : présence d'un serveur PostgreSQL derrière les catalogues
    @property
    def has_postgres(self) -> bool:
        """Whether the catalogs live in a reachable PostgreSQL (false for local file catalogs).

        Gates the operations that target the metadata server itself (vacuum,
        backup): local file catalogs and credential-less handles have none.
        """
        return bool(self.pg.get("host")) and not isinstance(self.connector_factory, FileConnectorFactory)

    # Poignée du catalogue de restitution
    def serving(
        self, location: DuckLakeLocation, sources: Mapping[str, DuckLakeLocation]
    ) -> ServingCatalog:
        """Return the handle on the serving catalog and its read-only sources.

        Args:
            location: Serving catalog and schema.
            sources: Source catalogs attached read-only, by alias.

        Returns:
            The handle (no connection opened).
        """
        return ServingCatalog(
            location, self.pg, self.s3, dict(sources), connector_factory=self.connector_factory
        )


# Dataset de la fabrique des poignées écrites
class DuckLakeCatalogsDataset(AbstractDataset[DuckLakeCatalogs, None]):
    """Read-only dataset handing out the :class:`DuckLakeCatalogs` factory.

    Args:
        credentials: ``ducklake`` entry of ``credentials.yml``.
        metadata: Free metadata, ignored by Kedro.

    Examples:
        >>> DuckLakeCatalogsDataset(credentials={"file_root": "/tmp/x"}).load().connector_factory.root
        '/tmp/x'
    """

    def __init__(
        self,
        *,
        credentials: Optional[Mapping[str, Any]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        self._pg, self._s3 = _ducklake_credentials(credentials)
        self._factory = connector_factory_for(credentials)
        self.metadata = metadata

    def load(self) -> DuckLakeCatalogs:
        """Return the factory (no connection opened)."""
        return DuckLakeCatalogs(self._pg, self._s3, self._factory)

    def save(self, data: Any) -> None:
        """Refuse any write: the factory is an input only.

        Raises:
            DatasetError: Always.
        """
        raise DatasetError("DuckLakeCatalogsDataset is read-only")

    def _describe(self) -> Dict[str, Any]:
        """Describe the dataset (connector kind only, never the credentials)."""
        return {"connector": type(self._factory).__name__}
