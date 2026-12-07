"""Construction of DuckLake connectors and readers of open connections.

:func:`build_connector` builds (never connects) the connector of a schema on a
PostgreSQL catalog and S3 data files; :class:`CheckedConnectorFactory` checks
the credentials first, with an explicit message naming the missing variable,
so that a catalog can be declared without secrets; :class:`FileConnectorFactory`
targets local file catalogs (local and test environments) with the same call
signature. :class:`ConnectionReader` and :class:`BorrowedReader` give a worker
a connection of its own, or lend the caller's one.

``dt_ducklake_manager`` is imported lazily inside the factories, so this module
stays importable without it.
"""
# Importation des modules
# Modules de base
import functools
import os
from typing import Any, Callable, Dict, Mapping, Optional, Sequence

# Modules du package
from armature.ducklake.location import DuckLakeLocation

# Identifiants obligatoires à la connexion : clé du mapping -> variable d'origine
# (nommée dans le message d'erreur, puisque credentials.yml la lit)
_PG_CREDENTIALS = {
    "host": "PGHOST",
    "port": "PGPORT",
    "user": "PGUSER",
    "password": "PGPASSWORD",
}
_S3_CREDENTIALS = {
    "endpoint": "AWS_S3_ENDPOINT",
    "access_key_id": "AWS_ACCESS_KEY_ID",
    "secret_access_key": "AWS_SECRET_ACCESS_KEY",
}


# Erreur d'identifiants manquants
class MissingCredentialsError(ValueError):
    """Raised when a DuckLake connection is attempted with incomplete credentials."""


# Lecteur de connexion ouvrant sa propre connexion à chaque usage
class ConnectionReader:
    """Picklable reader opening, then closing, its own DuckLake connection.

    Worker processes cannot share a DuckDB connection: each task enters the
    reader to get a connection of its own. The reader holds a *factory* of
    unconnected connectors (never a connection), so it can be sent to a process.

    Attributes:
        connector_factory: Picklable callable returning an unconnected connector
            (an object whose ``connect()`` returns the connection).
        setup_statements: SQL statements run on each new connection (session
            macros).

    Examples:
        >>> class _Conn:
        ...     def execute(self, sql): pass
        ...     def close(self): pass
        >>> class _Connector:
        ...     def connect(self): return _Conn()
        >>> with ConnectionReader(_Connector) as conn:
        ...     conn.execute("SELECT 1")
    """

    def __init__(
        self, connector_factory: Callable[[], Any], setup_statements: Sequence[str] = ()
    ) -> None:
        self.connector_factory = connector_factory
        self.setup_statements = tuple(setup_statements)
        self._connection: Any = None

    def __call__(self) -> "ConnectionReader":
        """Return a fresh, unopened reader sharing the same factory."""
        return ConnectionReader(self.connector_factory, self.setup_statements)

    def __enter__(self) -> Any:
        self._connection = self.connector_factory().connect()
        try:
            for statement in self.setup_statements:
                self._connection.execute(statement)
        except Exception:
            self._connection.close()
            raise
        return self._connection

    def __exit__(self, *exc: Any) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def __getstate__(self) -> Dict[str, Any]:
        return {"connector_factory": self.connector_factory,
                "setup_statements": self.setup_statements, "_connection": None}


# Lecteur d'une connexion déjà ouverte (exécution dans le processus appelant)
class BorrowedReader:
    """Reader lending an already open connection, which it never closes.

    Only usable in the calling process (a connection cannot be pickled).

    Attributes:
        connection: Open connection of the caller.

    Examples:
        >>> with BorrowedReader("conn") as conn:
        ...     conn
        'conn'
    """

    def __init__(self, connection: Any) -> None:
        self.connection = connection

    def __call__(self) -> "BorrowedReader":
        """Return the reader itself."""
        return self

    def __enter__(self) -> Any:
        return self.connection

    def __exit__(self, *exc: Any) -> None:
        return None

    def __getstate__(self) -> Dict[str, Any]:
        raise TypeError(
            "A borrowed connection cannot be sent to another process: "
            "give a ConnectionReader (connector factory) when n_jobs > 1."
        )


# Fonction de construction du connecteur DuckLake
def build_connector(
    location: DuckLakeLocation,
    pg: Mapping[str, Any],
    s3: Mapping[str, Any],
    *,
    create_db_if_missing: bool = True,
    read_only: bool = False,
) -> Any:
    """Build (never connect) the DuckLake connector of a schema.

    The PostgreSQL credential secret is named after the catalog alias
    (``ducklake_pg_<alias>``), so several catalogs can be attached to the same
    DuckDB session without overwriting each other's secret (a session reading
    several source catalogs at once needs one secret per catalog).

    Args:
        location: Catalog identity and data path of the schema.
        pg: PostgreSQL credentials, as returned by
            :func:`pg_credentials_from_env`.
        s3: S3 credentials, as returned by :func:`s3_credentials_from_env`.
        create_db_if_missing: Whether the catalog database is created when
            absent.
        read_only: Whether the catalog is attached ``READ_ONLY`` (source
            catalogs of the serving layer).

    Returns:
        An unconnected ``dt_ducklake_manager.DuckLakeConnector``.

    Raises:
        ImportError: If ``dt-ducklake-manager`` is not installed.

    Examples:
        >>> connector = build_connector(
        ...     location, pg_credentials_from_env(), s3_credentials_from_env()
        ... )  # doctest: +SKIP
    """
    # Import paresseux : le reste du paquet s'importe sans dt-ducklake-manager
    try:
        from dt_ducklake_manager import DuckLakeConnector
    except ImportError as exc:
        raise ImportError(
            "dt-ducklake-manager is required to build a DuckLake connector"
        ) from exc

    return DuckLakeConnector.from_postgres(
        data_path=location.data_url,
        dbname=location.dbname,
        host=pg["host"],
        port=pg["port"],
        user=pg["user"],
        password=pg["password"],
        create_db_if_missing=create_db_if_missing,
        # Secret propre au catalogue : plusieurs ATTACH sur une même session
        secret_name=f"ducklake_pg_{location.catalog_alias}",
        read_only=read_only,
        admin_dbname=pg["admin_dbname"],
        admin_user=pg["admin_user"],
        admin_password=pg["admin_password"],
        catalog_alias=location.catalog_alias,
        schema=location.schema,
        s3_endpoint=s3["endpoint"],
        s3_access_key_id=s3["access_key_id"],
        s3_secret_access_key=s3["secret_access_key"],
        s3_session_token=s3["session_token"],
    )


# Fonction de vérification des identifiants avant connexion
def require_credentials(
    pg: Optional[Mapping[str, Any]],
    s3: Optional[Mapping[str, Any]],
    *,
    what: str = "the DuckLake catalog",
) -> None:
    """Check that the credentials needed by a DuckLake connection are set.

    The Kedro credentials resolve unset environment variables to empty values,
    so that a catalog can be built without secrets: the error is raised here,
    at the first real operation, naming the missing variable.

    Args:
        pg: PostgreSQL credentials (``host``, ``port``, ``user``, ``password``…).
        s3: S3 credentials (``endpoint``, ``access_key_id``, ``secret_access_key``…).
        what: Description of the target, used in the message.

    Raises:
        MissingCredentialsError: If a mandatory value is missing or empty; the
            message starts with the variable name (``"PGHOST is not set: …"``).

    Examples:
        >>> require_credentials(  # doctest: +ELLIPSIS
        ...     {"host": "", "port": "5432", "user": "u", "password": "p"}, {}
        ... )
        Traceback (most recent call last):
        ...
        armature.ducklake.connector.MissingCredentialsError: PGHOST is not set: ...
    """
    for mapping, names, kind in ((pg, _PG_CREDENTIALS, "PostgreSQL"), (s3, _S3_CREDENTIALS, "S3")):
        for key, variable in names.items():
            if not (mapping or {}).get(key):
                raise MissingCredentialsError(
                    f"{variable} is not set: {kind} credential '{key}' is required to "
                    f"connect to {what} (environment variable read by credentials.yml)"
                )


# Fabrique de connecteur précédée de la vérification des identifiants
class CheckedConnectorFactory:
    """Connector factory that checks the credentials before building the connector.

    Picklable (it holds only the wrapped factory), so it can travel with a
    handle sent to a worker process.

    Args:
        factory: Wrapped factory, :func:`build_connector` by default.

    Examples:
        >>> CheckedConnectorFactory()(location, {}, {})  # doctest: +SKIP
        Traceback (most recent call last):
        ...
        MissingCredentialsError: PGHOST is not set: ...
    """

    def __init__(self, factory: Optional[Callable[..., Any]] = None) -> None:
        self.factory = factory

    def __call__(
        self,
        location: DuckLakeLocation,
        pg: Optional[Mapping[str, Any]],
        s3: Optional[Mapping[str, Any]],
        **kwargs: Any,
    ) -> Any:
        """Check the credentials, then build the connector (never connected)."""
        require_credentials(pg, s3, what=f"the DuckLake catalog '{location.catalog_alias}'")
        return (self.factory or build_connector)(location, pg, s3, **kwargs)


# Classe de connecteur à métadonnées SQLite locales (construite une seule fois)
@functools.lru_cache(maxsize=None)
def _sqlite_connector_class(base: type) -> type:
    """Return a ``DuckLakeConnector`` subclass suited to a local SQLite catalog.

    Two adjustments to the library connector:

    * the parent directories are created from the real file path: the library
      derives them from the ``sqlite:<path>`` attach target, which is not a
      valid directory name on Windows;
    * the SQLite metadata are attached with a write-ahead journal and a lock
      timeout, so that a reader connection (a worker, a read-only source
      catalog) waits for a writer of the same process instead of failing.

    Args:
        base: The ``DuckLakeConnector`` class (imported lazily by the caller).

    Returns:
        The subclass.
    """

    class SqliteFileConnector(base):  # type: ignore[misc, valid-type]
        """``DuckLakeConnector`` on a local SQLite metadata file."""

        # Chemin réel du fichier de métadonnées (sans le préfixe du backend)
        @property
        def metadata_file(self) -> str:
            return self.catalog_path.split(":", 1)[1]

        def _ensure_paths_exist(self) -> None:
            os.makedirs(os.path.dirname(self.metadata_file), exist_ok=True)
            os.makedirs(self.data_path, exist_ok=True)

        def _build_attach_sql(self) -> str:
            sql = super()._build_attach_sql()
            # Journal WAL (écriture seulement) et attente des verrous SQLite
            extra = ["META_BUSY_TIMEOUT 60000"]
            if not self.read_only:
                extra.insert(0, "META_JOURNAL_MODE 'WAL'")
            return f"{sql[:-1]}, {', '.join(extra)})"

    return SqliteFileConnector


# Fabrique de connecteurs vers des catalogues DuckLake locaux (fichiers)
class FileConnectorFactory:
    """Connector factory targeting local file catalogs instead of PostgreSQL + S3.

    One catalog per database name: the metadata live in
    ``<root>/<dbname>.sqlite`` (SQLite backend, which several connections of
    one process — or several worker processes — can attach at the same time,
    unlike a ``.ducklake`` DuckDB file locked by its first user) and the
    Parquet files under ``<root>/<dbname>_data/``. The bucket and the data path
    of the location are ignored: every table of a catalog shares its data
    directory, as on S3. Same call signature as :func:`build_connector`, and
    picklable (it holds a path only), so a handle built with it can travel to a
    worker process.

    Args:
        root: Directory holding the catalogs (created on first connection).

    Examples:
        >>> factory = FileConnectorFactory("/tmp/catalogs")
        >>> location = DuckLakeLocation(dbname="sales", catalog_alias="sales",
        ...     schema="orders", bucket="b", data_path="project/datasets/sales")
        >>> factory.paths(location)  # doctest: +SKIP
        ('/tmp/catalogs/sales.sqlite', '/tmp/catalogs/sales_data/')
    """

    def __init__(self, root: Any) -> None:
        self.root = str(root)

    # Chemins du catalogue et des données d'un emplacement
    def paths(self, location: DuckLakeLocation) -> tuple:
        """Return ``(metadata file, data directory)`` of the catalog of ``location``."""
        from pathlib import Path

        root = Path(self.root)
        return (root / f"{location.dbname}.sqlite").as_posix(), (root / f"{location.dbname}_data").as_posix() + "/"

    def __call__(
        self,
        location: DuckLakeLocation,
        pg: Optional[Mapping[str, Any]] = None,
        s3: Optional[Mapping[str, Any]] = None,
        *,
        create_db_if_missing: bool = True,
        read_only: bool = False,
    ) -> Any:
        """Build (never connect) the file connector of ``location``.

        Args:
            location: Catalog identity and schema.
            pg: Ignored (no PostgreSQL server).
            s3: Ignored (no object storage).
            create_db_if_missing: Ignored: a file catalog is created on attach.
            read_only: Whether the catalog is attached ``READ_ONLY``.

        Returns:
            An unconnected ``dt_ducklake_manager.DuckLakeConnector``.

        Raises:
            ImportError: If ``dt-ducklake-manager`` is not installed.
        """
        try:
            from dt_ducklake_manager import DuckLakeConnector
        except ImportError as exc:
            raise ImportError(
                "dt-ducklake-manager is required to build a DuckLake connector"
            ) from exc

        catalog_path, data_path = self.paths(location)
        return _sqlite_connector_class(DuckLakeConnector)(
            catalog_path=f"sqlite:{catalog_path}",
            data_path=data_path,
            catalog_type="sqlite",
            catalog_alias=location.catalog_alias,
            schema=location.schema,
            read_only=read_only,
        )

    def __eq__(self, other: Any) -> bool:
        return isinstance(other, FileConnectorFactory) and other.root == self.root

    def __hash__(self) -> int:
        return hash((FileConnectorFactory, self.root))


# Fonction de choix de la fabrique de connecteurs d'après les identifiants
def connector_factory_for(credentials: Optional[Mapping[str, Any]]) -> Callable[..., Any]:
    """Choose the connector factory of a ``ducklake`` credentials entry.

    A ``file_root`` key (local and test environments) selects local file
    catalogs under that directory; otherwise the catalogs are PostgreSQL +
    S3, with the credentials checked before the first connection.

    Args:
        credentials: ``ducklake`` entry of ``credentials.yml``, or ``None``.

    Returns:
        A connector factory with the signature of :func:`build_connector`.

    Examples:
        >>> isinstance(connector_factory_for({"file_root": "/tmp/x"}), FileConnectorFactory)
        True
        >>> isinstance(connector_factory_for(None), CheckedConnectorFactory)
        True
    """
    root = (credentials or {}).get("file_root")
    return FileConnectorFactory(root) if root else CheckedConnectorFactory()

