"""Kedro dataset of the freshness registries, usable without any extra.

The data of the dataset is a **handle** (the registry itself, whose fragments
are read on first access), never a document loaded whole: a node receives the
registry, decides what to compute, records what it did, and the fragments it
modified are the only ones written back.

A catalog may also name the dataset ``armature.kedro.datasets.FreshnessRegistryDataset``,
next to the datasets of the DuckLake tables; a project without DuckLake names
it here, where nothing else is imported.
"""
# Importation des modules
# Modules de base
import string
from typing import Any, Dict, List, Mapping, Optional

# Kedro
from kedro.io import AbstractDataset, DatasetError

# Modules internes
from armature.freshness import FreshnessRegistry, Unit
from armature.kedro.config_check import ExpectedRegistry


# Fonction de construction des options S3 du chargeur JSON
def s3_storage_options(s3: Optional[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    """Translate the ``s3`` credentials into the connection options of the JSON storage.

    Args:
        s3: ``s3`` entry of ``credentials.yml``.

    Returns:
        ``aws_access_key_id``, ``aws_secret_access_key``, ``aws_session_token``
        (when set) and ``endpoint_url`` (``https://`` added to a bare host);
        ``None`` without access key, the storage then relying on the
        environment (:data:`armature.freshness.storage.S3_ENVIRONMENT`).

    Examples:
        >>> s3_storage_options({"endpoint": "minio.example", "access_key_id": "k",
        ...                     "secret_access_key": "s", "session_token": None})
        {'aws_access_key_id': 'k', 'aws_secret_access_key': 's', 'endpoint_url': 'https://minio.example'}
        >>> s3_storage_options({"access_key_id": ""}) is None
        True
    """
    s3 = s3 or {}
    if not s3.get("access_key_id"):
        return None
    options: Dict[str, Any] = {
        "aws_access_key_id": s3["access_key_id"],
        "aws_secret_access_key": s3.get("secret_access_key"),
    }
    if s3.get("session_token"):
        options["aws_session_token"] = s3["session_token"]
    endpoint = s3.get("endpoint")
    if endpoint:
        options["endpoint_url"] = endpoint if "://" in str(endpoint) else f"https://{endpoint}"
    return options


# Fonction d'extraction des champs d'un gabarit de chemin
def template_fields(path_template: str) -> List[str]:
    """Return the field names of a fragment path template, in order.

    Examples:
        >>> template_fields("project/state/{edition}/{entity}.json")
        ['edition', 'entity']
    """
    return [name for _, name, _, _ in string.Formatter().parse(path_template) if name]


# Libellé de fragment : valeurs des champs du gabarit
class _ShardLabel:
    """Picklable ``unit -> fragment label`` function (values of the template fields)."""

    def __init__(self, fields: List[str], separator: str) -> None:
        self.fields = list(fields)
        self.separator = separator

    def __call__(self, unit: Unit) -> str:
        if not self.fields:
            return unit.key
        return self.separator.join(str(unit.get(name)) for name in self.fields)


# Registre de fraîcheur
class FreshnessRegistryDataset(AbstractDataset[FreshnessRegistry, FreshnessRegistry]):
    """Dataset whose data is the freshness registry of one step.

    The registry is split into JSON fragments (``path_template`` formatted with
    the dimensions of each unit) and loaded lazily; two pods working on
    disjoint fragments never lose each other's entries.

    Args:
        path_template: Fragment path template, relative to ``bucket`` (or a
            local path without bucket), e.g.
            ``"project/state/indicators/{edition}.json"``.
        step: Step name recorded in each fragment (``"indicators"``…).
        bucket: S3 bucket; ``None`` for local storage.
        credentials: ``s3`` entry of ``credentials.yml``; empty values rely on
            the environment of the S3 client.
        shard_separator: Separator of the field values in the fragment label.
        metadata: Free metadata, ignored by Kedro.

    Examples:
        >>> dataset = FreshnessRegistryDataset(
        ...     path_template="state/{vintage}.json", step="network")
        >>> registry = dataset.load()
        >>> registry.path_of(Unit.of(vintage="E2017")), registry.shard_of(Unit.of(vintage="E2017"))
        ('state/E2017.json', 'E2017')
    """

    def __init__(
        self,
        *,
        path_template: str,
        step: str,
        bucket: Optional[str] = None,
        credentials: Optional[Mapping[str, Any]] = None,
        shard_separator: str = "/",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        self._path_template = str(path_template)
        self._step = step
        self._bucket = bucket
        self._storage_options = s3_storage_options(credentials)
        self._shard_separator = shard_separator
        self.metadata = metadata

    # Chargement : registre paresseux (aucun fragment lu)
    def load(self) -> FreshnessRegistry:
        """Return a fresh registry; fragments are read on first access.

        Returns:
            The registry.
        """
        return FreshnessRegistry(
            self._path_template,
            self._bucket,
            self._step,
            shard_of=_ShardLabel(template_fields(self._path_template), self._shard_separator),
            storage_options=self._storage_options,
        )

    # Sauvegarde : fragments modifiés seulement
    def save(self, data: FreshnessRegistry) -> None:
        """Write the fragments of the registry modified since its last save.

        Args:
            data: The registry returned by the node.

        Raises:
            DatasetError: If ``data`` is not a registry of this dataset.
        """
        if not isinstance(data, FreshnessRegistry):
            raise DatasetError(
                f"FreshnessRegistryDataset '{self._step}' expects a FreshnessRegistry, "
                f"got {type(data).__name__}"
            )
        if (data.path_template, data.bucket) != (self._path_template, self._bucket):
            raise DatasetError(
                f"Registry '{data.path_template}' returned for the dataset of "
                f"'{self._path_template}'"
            )
        data.save()

    # Désignation comparée aux attendus du projet
    def designation(self) -> ExpectedRegistry:
        """Return what the dataset designates, for the checks of the catalog.

        Returns:
            Path template, bucket and step of the registry.
        """
        return ExpectedRegistry(self._path_template, self._bucket, self._step)

    # Description du dataset (sans identifiants)
    def _describe(self) -> Dict[str, Any]:
        """Describe the dataset (template and bucket, never the credentials)."""
        return {"path_template": self._path_template, "bucket": self._bucket, "step": self._step}
