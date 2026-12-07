"""Write handle of a DuckLake fact table and write options of the steps.

:class:`DuckLakeTable` is the single write handle of the computation steps:
creation of a schema on first write, upsert by primary key afterwards, addition
of the columns of a new metric through the native API of
``dt-ducklake-manager`` (never a hand-written ``ALTER TABLE``), transactional
replacement of a slice of rows, run identifier and commit message on every
snapshot. The handle either borrows a connection opened by its caller, or —
built by :meth:`DuckLakeTable.lazy`, as the Kedro datasets do — holds only the
location and credentials of its table and opens a connection on demand. The
credentials are then checked before any connection, with an explicit message
(``"PGHOST is not set: …"``), so that a catalog can be instantiated without
secrets.

``dt_ducklake_manager`` and ``statflows`` are imported lazily, so this module
stays importable without them (only the DuckLake write path requires them).
"""
# Importation des modules
# Modules de base
import itertools
import logging
import os
from contextlib import contextmanager
from functools import partial
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence

# Modules du package
from armature.ducklake.connector import BorrowedReader, CheckedConnectorFactory, ConnectionReader
from armature.ducklake.location import DuckLakeLocation

# Initialisation du logger
logger = logging.getLogger(__name__)


# Fonction de lecture de l'identifiant d'exécution Argo
def workflow_run_id(environ: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """Return the Argo workflow id recorded on the DuckLake snapshots.

    Args:
        environ: Environment mapping; ``os.environ`` when ``None``.

    Returns:
        ``WORKFLOW_ID`` when defined and not empty, else ``None`` (local run:
        the write stays valid, without run identifier).

    Examples:
        >>> workflow_run_id({"WORKFLOW_ID": "wf-1"}), workflow_run_id({})
        ('wf-1', None)
    """
    # Environnement par défaut : celui du processus
    env = os.environ if environ is None else environ
    return env.get("WORKFLOW_ID") or None


# Poignée d'écriture d'une table de faits DuckLake
class DuckLakeTable:
    """Write handle of one DuckLake fact table (creation, upsert, column addition).

    Single entry point of the computation steps into ``dt-ducklake-manager``:
    the first write creates the schema (``DuckLakeTablesBuilder``, through
    ``statflows.write_dataframe``), the next ones upsert by primary key
    (``DatabaseUpdater.update_database``). The schema evolves through the
    library only, never through hand-written ``ALTER TABLE`` statements:

    * a column of the frame absent from the table (a new metric) is added
      before the upsert when ``allow_new_columns`` is true, with its metadata
      row; the rows not rewritten carry ``NULL`` until their recomputation;
    * a column of the table absent from the frame keeps its stored values on
      the rows the upsert updates (the library only sets the columns of the
      frame) and is ``NULL`` on the rows it inserts;
    * columns are never dropped nor retyped;
    * :meth:`add_columns` spreads a new column over existing rows by primary
      key without rewriting the other columns, for one-off migrations.

    Every write carries a run identifier (the Argo workflow) and a commit
    message, recorded on the DuckLake snapshot, and leaves the compaction to
    the planned maintenance pass by default.

    ``dt_ducklake_manager`` and ``statflows`` are imported lazily, so that this
    module stays importable without them.

    Two modes:

    * **borrowed connection** (``DuckLakeTable(conn, alias, schema)``): the
      caller owns the open connection, the handle never closes it;
    * **lazy handle** (:meth:`lazy`, the Kedro datasets): the handle holds the
      location and the credentials only, never a connection; :meth:`connect`
      opens one (credentials checked first) and every operation called without
      an open connection opens a short-lived one.

    Args:
        conn: Open DuckLake connection, owned by the caller (``None`` for a lazy
            handle).
        catalog_alias: Alias under which the catalog is attached.
        schema: Schema holding the fact table.
        categorical_threshold: Maximum cardinality for a text column to become
            a dimension table at creation; ``None`` disables dimension tables.
        label: Optional prefix identifying the table in the logs.
        location: Catalog identity and data path (lazy handle).
        pg: PostgreSQL credentials (lazy handle).
        s3: S3 credentials (lazy handle).
        connector_factory: Builds an unconnected connector from
            ``(location, pg, s3)``; by default :func:`build_connector` preceded by
            :func:`require_credentials` (a file-catalog factory in tests).

    Examples:
        >>> table = DuckLakeTable(conn, "sales", "orders")  # doctest: +SKIP
        >>> table.upsert(df, ["region", "item"], run_id="wf-1",
        ...              commit_message="compute_x north")  # doctest: +SKIP
        True
        >>> lazy = DuckLakeTable.lazy(DuckLakeLocation(
        ...     dbname="sales", catalog_alias="sales", schema="orders",
        ...     bucket="b", data_path="project/datasets/sales"), pg={}, s3={})
        >>> lazy.qualified_name, lazy.conn is None
        ('"sales"."orders"."fact_table"', True)
    """

    def __init__(
        self,
        conn: Any,
        catalog_alias: str,
        schema: str,
        *,
        categorical_threshold: Optional[int] = None,
        label: Optional[str] = None,
        location: Optional[DuckLakeLocation] = None,
        pg: Optional[Mapping[str, Any]] = None,
        s3: Optional[Mapping[str, Any]] = None,
        connector_factory: Optional[Callable[..., Any]] = None,
    ) -> None:
        self.conn = conn
        self.catalog_alias = catalog_alias
        self.schema = schema
        self.categorical_threshold = categorical_threshold
        self.label = label
        self.location = location
        self.pg = pg
        self.s3 = s3
        self.connector_factory = connector_factory

    # Constructeur d'une poignée paresseuse (aucune connexion)
    @classmethod
    def lazy(
        cls,
        location: DuckLakeLocation,
        pg: Optional[Mapping[str, Any]],
        s3: Optional[Mapping[str, Any]],
        *,
        connector_factory: Optional[Callable[..., Any]] = None,
        categorical_threshold: Optional[int] = None,
        label: Optional[str] = None,
    ) -> "DuckLakeTable":
        """Build a handle that holds a location and credentials, never a connection.

        Args:
            location: Catalog identity, schema and data path of the table.
            pg: PostgreSQL credentials (``credentials.yml`` entry ``ducklake_postgres``).
            s3: S3 credentials (``credentials.yml`` entry ``s3``).
            connector_factory: Factory of unconnected connectors; checked
                :func:`build_connector` by default.
            categorical_threshold: See the class arguments.
            label: See the class arguments.

        Returns:
            The lazy handle.
        """
        return cls(
            None,
            location.catalog_alias,
            location.schema,
            categorical_threshold=categorical_threshold,
            label=label,
            location=location,
            pg=pg,
            s3=s3,
            connector_factory=connector_factory,
        )

    # Propriété : nom qualifié de la table de faits
    @property
    def qualified_name(self) -> str:
        """Quoted qualified name of the fact table (``"alias"."schema"."table"``)."""
        table = self.location.table if self.location is not None else "fact_table"
        return f'"{self.catalog_alias}"."{self.schema}"."{table}"'

    # Gestionnaire de contexte : connexion ouverte à la demande
    @contextmanager
    def connect(self) -> Iterator[Any]:
        """Yield an open connection attached to the catalog of the table.

        A borrowed connection is yielded as is (and left open). A lazy handle
        checks its credentials, opens a connection positioned on its schema,
        binds it for the duration of the block, then closes it.

        Yields:
            The open DuckDB connection.

        Raises:
            MissingCredentialsError: If a mandatory credential is empty.
            RuntimeError: If the handle has neither a connection nor a location.
        """
        # Connexion empruntée : l'appelant la possède et la ferme
        if self.conn is not None:
            yield self.conn
            return
        if self.location is None:
            raise RuntimeError(
                f"DuckLakeTable '{self.schema}' has neither an open connection nor a location"
            )
        factory = self.connector_factory or CheckedConnectorFactory()
        conn = factory(self.location, self.pg, self.s3).connect()
        self.conn = conn
        try:
            yield conn
        finally:
            self.conn = None
            conn.close()

    # Connecteur non connecté de la poignée (bibliothèques attendant un connecteur)
    def connector(self) -> Any:
        """Return the unconnected connector of a lazy handle.

        For the libraries that take a connector rather than a connection
        (``statflows.download_updates``, the reference publication): its
        ``connect()`` opens a connection positioned on the schema of the table.

        Returns:
            The connector built by the handle's factory (credentials checked
            first by the default factory).

        Raises:
            RuntimeError: If the handle borrows a connection (no location).
        """
        if self.location is None:
            raise RuntimeError(
                f"DuckLakeTable '{self.schema}' borrows a connection: it has no connector"
            )
        factory = self.connector_factory or CheckedConnectorFactory()
        return factory(self.location, self.pg, self.s3)

    # Lecteur de connexion transmissible aux processus de calcul
    def reader(self, setup_statements: Sequence[str] = ()) -> Any:
        """Return a reader giving each worker a connection of its own.

        Args:
            setup_statements: SQL statements run on each new connection
                (session macros).

        Returns:
            A picklable :class:`ConnectionReader` for a lazy handle; a
            :class:`BorrowedReader` lending the bound connection otherwise
            (usable in the calling process only, i.e. with one job).

        Raises:
            RuntimeError: If the handle has neither a connection nor a location.
        """
        if self.location is not None:
            return ConnectionReader(
                partial(
                    self.connector_factory or CheckedConnectorFactory(),
                    self.location, self.pg, self.s3,
                ),
                setup_statements,
            )
        if self.conn is None:
            raise RuntimeError(
                f"DuckLakeTable '{self.schema}' has neither an open connection nor a location"
            )
        return BorrowedReader(self.conn)

    # Connexion d'une opération : fournie, liée à la poignée, sinon ouverte pour elle
    @contextmanager
    def _session(self, conn: Any = None) -> Iterator[Any]:
        """Yield the connection of one operation (opened on demand)."""
        if conn is not None:
            yield conn
            return
        with self.connect() as opened:
            yield opened

    # Existence de la table de faits
    def exists(self, conn: Any = None) -> bool:
        """Tell whether the fact table of the schema exists.

        Args:
            conn: Connection to use instead of the handle's one.

        Returns:
            ``True`` when the fact table exists.

        Raises:
            MissingCredentialsError: If a lazy handle lacks a credential.
        """
        from statflows.storage.ducklake.tables import fact_table_exists

        with self._session(conn) as session:
            return fact_table_exists(session, self.catalog_alias, self.schema)

    # Lecture SQL avec paramètres liés
    def query(
        self, sql: str, params: Optional[Sequence[Any]] = None, *, conn: Any = None
    ) -> Any:
        """Run a read query and return its result as a pandas DataFrame.

        Filters are pushed down in SQL (bound parameters ``?``): the table is
        never read in full.

        Args:
            sql: Query, referencing the table by :attr:`qualified_name`.
            params: Values bound to the ``?`` placeholders.
            conn: Connection to use instead of the handle's one.

        Returns:
            The result frame.

        Raises:
            MissingCredentialsError: If a lazy handle lacks a credential.

        Examples:
            >>> table.query(  # doctest: +SKIP
            ...     f'SELECT * FROM {table.qualified_name} WHERE "year" = ?', [2020]
            ... )
        """
        with self._session(conn) as session:
            if params is None:
                return session.execute(sql).df()
            return session.execute(sql, list(params)).df()

    # Ajout des colonnes absentes de la table (nouvelle métrique), sans écrire de ligne
    def add_missing_columns(self, df: Any, *, conn: Any = None) -> List[str]:
        """Add to the fact table the columns of ``df`` it lacks, without writing rows.

        The columns are added by the library (``ALTER TABLE … ADD COLUMN`` with
        its metadata row, type inferred from ``df``), exactly as an upsert with
        ``allow_new_columns`` would; existing rows carry ``NULL``. A missing
        table is left alone: its first write creates every column.

        Args:
            df: Frame (pandas, polars or narwhals) carrying the new columns.
            conn: Connection to use instead of the handle's one.

        Returns:
            The added columns, in frame order (empty when none).

        Raises:
            ImportError: If ``dt-ducklake-manager`` is not installed.
            MissingCredentialsError: If a lazy handle lacks a credential.
        """
        import narwhals as nw

        with self._session(conn) as session:
            if not self.exists(session):
                return []
            updater = self._updater(session)
            frame = nw.from_native(df, eager_only=True)
            existing = set(updater._get_fact_table_columns())
            missing = [column for column in frame.columns if column not in existing]
            if missing:
                # Routine d'ajout de colonnes de la bibliothèque (celle de l'upsert) ;
                # dès dt-ducklake-manager 0.4, le 3e argument est un dictionnaire de
                # métadonnées d'interface déjà normalisé (vide : aucun champ d'interface)
                updater._add_new_columns_from_update(frame, missing, {})
                updater._invalidate_metadata_cache()
            return missing

    # Gestionnaire de mise à jour de la bibliothèque
    def _updater(self, conn: Any) -> Any:
        """Build the ``DatabaseUpdater`` of the schema."""
        from dt_ducklake_manager import DatabaseUpdater

        return DatabaseUpdater(
            connection=conn,
            categorical_threshold=self.categorical_threshold,
            catalog_alias=self.catalog_alias,
            schema=self.schema,
        )

    # Création de la table par le premier lot
    def _create(
        self,
        conn: Any,
        df: Any,
        primary_keys: Sequence[str],
        build_options: Optional[Mapping[str, Any]],
        run_id: Optional[str],
        commit_message: Optional[str],
    ) -> None:
        """Create the schema from a first frame (metadata, dimensions, fact table)."""
        from statflows.storage.ducklake.tables import write_dataframe

        write_dataframe(
            conn,
            df,
            list(primary_keys),
            catalog_alias=self.catalog_alias,
            schema=self.schema,
            categorical_threshold=self.categorical_threshold,
            label=self.label,
            # Écriture seule : le compactage est laissé à la maintenance quotidienne
            update_options={"compact_after_update": False},
            build_options=build_options,
            run_id=run_id,
            commit_message=commit_message,
        )

    # Insertion ou mise à jour d'un jeu de données
    def upsert(
        self,
        df: Any,
        primary_keys: Sequence[str],
        *,
        allow_new_columns: bool = True,
        compact_after_update: bool = False,
        run_id: Optional[str] = None,
        commit_message: Optional[str] = None,
        conn: Any = None,
        build_options: Optional[Mapping[str, Any]] = None,
        delete_where: Optional[str] = None,
    ) -> bool:
        """Create the schema on first write, else upsert by primary key.

        Args:
            df: Frame to write (any ``IntoDataFrame``: pandas, polars,
                narwhals). It may carry a subset of the table columns: the
                columns it lacks keep their stored values on the updated rows.
            primary_keys: Primary-key columns (used at creation; the upsert
                uses the keys recorded in the table metadata).
            allow_new_columns: Whether columns of ``df`` absent from the table
                are added before the upsert (``ALTER TABLE … ADD COLUMN`` and
                metadata row, by the library). When false, an unknown column
                raises ``ValueError``.
            compact_after_update: Whether to compact right after the commit;
                false by default, the compaction being left to the planned
                maintenance pass.
            run_id: Run identifier recorded on the snapshot.
            commit_message: Commit message recorded on the snapshot.
            conn: Connection to use instead of the handle's one (a lazy handle
                opens one for the call when neither is available).
            build_options: Extra arguments of the creation
                (``{"partition_by": [...]}``), ignored on an existing table.
            delete_where: SQL condition on the fact table: the matching rows
                are deleted in the same transaction as the upsert, so that the
                frame **replaces** that slice of the table (rows no longer
                produced disappear). ``None`` upserts only.

        Returns:
            ``True`` when the schema was created by this call, ``False`` when
            it was updated.

        Raises:
            ImportError: If ``dt-ducklake-manager`` is not installed.
            ValueError: If ``df`` carries an unknown column while
                ``allow_new_columns`` is false, or if the library reports a
                failed update.
        """
        with self._session(conn) as conn:
            # Remplacement d'une tranche : suppression et upsert dans une transaction
            if delete_where is not None:
                return self.upsert_many(
                    [df], primary_keys, delete_where=delete_where,
                    allow_new_columns=allow_new_columns, run_id=run_id,
                    commit_message=commit_message, conn=conn, build_options=build_options,
                )
            # Première écriture : création du schéma
            if not self.exists(conn):
                self._create(conn, df, primary_keys, build_options, run_id, commit_message)
                return True
            # Table existante : upsert par la bibliothèque (évolution de schéma native)
            success = self._updater(conn).update_database(
                df,
                use_transaction=True,
                compact_after_update=compact_after_update,
                allow_new_columns=allow_new_columns,
                run_id=run_id,
                commit_message=commit_message,
            )
            if not success:
                raise ValueError(
                    f"{self.label + ': ' if self.label else ''}DatabaseUpdater reported "
                    f"failure for schema '{self.schema}'"
                )
            return False

    # Remplacement transactionnel d'une tranche de la table par plusieurs lots
    def upsert_many(
        self,
        frames: Iterable[Any],
        primary_keys: Sequence[str],
        *,
        delete_where: Optional[str] = None,
        allow_new_columns: bool = True,
        run_id: Optional[str] = None,
        commit_message: Optional[str] = None,
        commit_info: Optional[Mapping[str, Any]] = None,
        conn: Any = None,
        build_options: Optional[Mapping[str, Any]] = None,
    ) -> bool:
        """Delete a slice of the table, then upsert several frames, atomically.

        On an existing table: ``BEGIN``; delete the rows matching
        ``delete_where`` (if any); upsert every non-empty frame; record the
        commit message; ``COMMIT``. Any failure rolls the whole operation back,
        so the table is never left with a slice half replaced. This is how a
        long table whose set of rows may change between two computations (a
        diagnostic emitted by one fit and not by the next) is kept exact.

        On a missing table, the first non-empty frame creates it (its own
        transaction) and the next ones are upserted in a second transaction.

        Args:
            frames: Frames to write, all with the same primary key.
            primary_keys: Primary-key columns (used at creation).
            delete_where: SQL condition selecting the rows to replace; ``None``
                deletes nothing.
            allow_new_columns: Whether new columns may be added (see
                :meth:`upsert`).
            run_id: Run identifier recorded on the snapshot.
            commit_message: Commit message recorded on the snapshot.
            commit_info: Extra JSON fields recorded on the snapshot.
            conn: Connection to use instead of the handle's one.
            build_options: Extra arguments of the creation.

        Returns:
            ``True`` when the schema was created by this call.

        Raises:
            ImportError: If ``dt-ducklake-manager`` is not installed.
            RuntimeError: If the deletion or an upsert fails (after rollback).
            ValueError: If a frame carries an unknown column while
                ``allow_new_columns`` is false (after rollback).
        """
        from dt_ducklake_manager.operations.deleter import DatabaseDeleter

        with self._session(conn) as conn:
            # Lots non vides, parcourus paresseusement : un appelant qui produit ses
            # lots par tranches (une année de données) garde une mémoire bornée à un lot
            non_empty = (frame for frame in frames if len(frame) > 0)
            created = False
            # Table absente : création par le premier lot non vide, rien à supprimer
            if not self.exists(conn):
                first = next(non_empty, None)
                if first is None:
                    return False
                self._create(conn, first, primary_keys, build_options, run_id, commit_message)
                created = True
                delete_where = None
            # Lot suivant lu d'avance : aucune transaction vide n'est ouverte
            following = next(non_empty, None)
            if following is None and delete_where is None:
                return created
        pending = itertools.chain([following] if following is not None else [], non_empty)

        updater = self._updater(conn)
        conn.begin()
        try:
            # Suppression de la tranche remplacée, sans nettoyage de colonnes : une
            # colonne vidée par la suppression est réécrite par l'upsert qui suit
            if delete_where is not None:
                deleter = DatabaseDeleter(
                    connection=conn, catalog_alias=self.catalog_alias, schema=self.schema
                )
                report = deleter.delete_rows(
                    delete_where, use_transaction=False, perform_cleanup=False,
                    compact_after_update=False,
                )
                if any("failed" in str(warning).lower() for warning in report.warnings):
                    raise RuntimeError(
                        f"Deletion of '{delete_where}' in '{self.schema}' failed: {report.warnings}"
                    )
            for frame in pending:
                ok = updater.update_database(
                    frame, use_transaction=False, compact_after_update=False,
                    allow_new_columns=allow_new_columns,
                )
                if not ok:
                    raise RuntimeError(f"Upsert into '{self.schema}' failed")
            self._commit_message(conn, run_id, commit_message, commit_info)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        return created

    # Message de commit d'une transaction ouverte par la poignée
    def _commit_message(
        self,
        conn: Any,
        run_id: Optional[str],
        commit_message: Optional[str],
        commit_info: Optional[Mapping[str, Any]],
    ) -> None:
        """Record the run id and message on the snapshot (never fails the write)."""
        import json

        if run_id is None and commit_message is None and not commit_info:
            return
        try:
            conn.execute(
                f"CALL ducklake_set_commit_message('{self.catalog_alias}', ?, ?, extra_info := ?)",
                [run_id, commit_message, json.dumps(dict(commit_info or {}))],
            )
        except Exception as exc:  # pragma: no cover - traçabilité seulement
            # Connexion sans catalogue DuckLake réel : écriture conservée
            logger.debug("Message de commit non enregistré : %s", exc)

    # Diffusion de colonnes nouvelles sur les lignes existantes (migrations)
    def add_columns(
        self,
        df: Any,
        overwrite: bool = False,
        *,
        compact_after_update: bool = False,
        run_id: Optional[str] = None,
        commit_message: Optional[str] = None,
        conn: Any = None,
    ) -> Any:
        """Spread value columns onto existing rows by primary key (one-off migrations).

        ``df`` carries every primary-key column and the columns to add; the
        library adds the columns, updates the matching rows in a single
        ``UPDATE … FROM`` and inserts the unknown keys, other columns left
        ``NULL``. The pipeline itself recomputes whole rows (:meth:`upsert`):
        this method is reserved to migrations.

        Args:
            df: Primary keys plus the value columns to add, unique on the keys.
            overwrite: Whether a column already in the table may be rewritten.
            compact_after_update: Whether to compact right after the commit.
            run_id: Run identifier recorded on the snapshot.
            commit_message: Commit message recorded on the snapshot.
            conn: Connection to use instead of the handle's one.

        Returns:
            The ``OperationReport`` of the library.

        Raises:
            ImportError: If ``dt-ducklake-manager`` is not installed.
            ValueError: If a key is missing or null, if ``df`` is not unique on
                the keys, or if a column exists while ``overwrite`` is false.
        """
        with self._session(conn) as session:
            return self._updater(session).add_columns(
                df,
                overwrite=overwrite,
                compact_after_update=compact_after_update,
                run_id=run_id,
                commit_message=commit_message,
            )

    # Écrivain lié aux options d'une étape
    def writer(
        self,
        *,
        build_options: Optional[Mapping[str, Any]] = None,
        run_id: Optional[str] = None,
        commit_message: Optional[str] = None,
    ) -> Callable[[Any, Sequence[str]], bool]:
        """Return a ``(frame, primary_keys) -> created`` writer bound to options.

        Used by the methodology runners, which know neither DuckLake nor this
        module: they receive the writer and call it with their result.

        Args:
            build_options: Extra arguments of the creation.
            run_id: Run identifier recorded on the snapshots.
            commit_message: Commit message recorded on the snapshots.

        Returns:
            The writer.
        """
        def write(df: Any, primary_keys: Sequence[str]) -> bool:
            return self.upsert(
                df, primary_keys, build_options=build_options, run_id=run_id,
                commit_message=commit_message,
            )

        return write


# Fonction de lecture de l'alias effectif du catalogue d'une poignée
def attached_catalog_alias(table: Any) -> str:
    """Return the alias under which the catalog of a table handle is attached.

    The alias is the one of the connector actually built (the configured one
    for the production factory), so that the qualified names of the writes
    match the attached catalog; a handle borrowing a connection keeps its own.

    Args:
        table: :class:`DuckLakeTable`.

    Returns:
        The catalog alias.
    """
    if getattr(table, "location", None) is None:
        return table.catalog_alias
    return table.connector().catalog_alias


# Fonction de construction des options d'écriture des étapes de calcul
def compute_write_options(
    commit_message: str,
    environ: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Build the ``write_dataframe`` options shared by the computation steps.

    The computation steps add the columns of a new metric on the fly (a metric
    added to the configuration becomes a new column without any migration) and
    leave the compaction to a planned maintenance pass, so that a write never
    pays for a rewrite of the table. Every write carries the Argo workflow id
    and an explicit message: they appear on the DuckLake snapshot, which ties a
    write back to its execution.

    Args:
        commit_message: Message recorded on the snapshot, ``"<script> <unit>"``.
        environ: Environment mapping; ``os.environ`` when ``None``.

    Returns:
        Keyword arguments for ``statflows.write_dataframe``: ``update_options``
        (``allow_new_columns=True``, ``compact_after_update=False``), ``run_id``
        (``WORKFLOW_ID`` when defined, else ``None``) and ``commit_message``.

    Examples:
        >>> options = compute_write_options("compute_x orders", {"WORKFLOW_ID": "wf-1"})
        >>> options["run_id"], options["update_options"]["allow_new_columns"]
        ('wf-1', True)
        >>> compute_write_options("compute_x", {})["run_id"] is None
        True
    """
    # Environnement par défaut : celui du processus
    env = os.environ if environ is None else environ
    return {
        "update_options": {"allow_new_columns": True, "compact_after_update": False},
        # Hors Argo, la variable est absente : l'écriture reste valide, sans run_id
        "run_id": env.get("WORKFLOW_ID") or None,
        "commit_message": commit_message,
    }


# Fonction de construction des options de tamponnage du téléchargement
def download_buffering_options(
    buffering: Optional[Mapping[str, Any]],
    shard_key: Optional[Callable[[Any], str]] = None,
    environ: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Translate ``DOWNLOADS.<DATAFLOW>.BUFFERING`` into ``download_updates`` arguments.

    Without a ``BUFFERING`` block, the result reproduces the unbuffered historical
    behaviour of ``statflows`` (registry rewritten and DuckLake written after every
    query), except for the compaction, which stays disabled unless the configuration
    asks for it.

    Args:
        buffering: ``BUFFERING`` mapping of the dataflow configuration (``None`` or
            empty for the historical behaviour).
        shard_key: Callable ``query -> fragment name`` used when ``SHARD_REGISTRY``
            is true; the key is chosen by the caller for its source (one fragment
            per value of the dimension the queries are split on).
        environ: Environment mapping; ``os.environ`` when ``None``.

    Returns:
        Keyword arguments for ``statflows.download_updates``:
        ``registry_flush_every``, ``registry_flush_seconds``,
        ``registry_shard_key``, ``write_batch_rows``, ``write_batch_queries``,
        ``update_options`` (``compact_after_update``), ``ducklake_options`` and
        ``run_id`` (``WORKFLOW_ID`` when defined).

    Raises:
        ValueError: If ``SHARD_REGISTRY`` is true and no ``shard_key`` is given.

    Examples:
        >>> options = download_buffering_options(
        ...     {"REGISTRY_FLUSH_EVERY": 500, "SHARD_REGISTRY": True},
        ...     shard_key=lambda query: "north",
        ...     environ={},
        ... )
        >>> options["registry_flush_every"], options["registry_shard_key"] is not None
        (500, True)
        >>> download_buffering_options(None, environ={})["registry_flush_every"]
        1
    """
    # Environnement par défaut : celui du processus
    env = os.environ if environ is None else environ
    config = buffering or {}
    # Fragmentation du registre : la clé de fragment est propre à la source
    if config.get("SHARD_REGISTRY") and shard_key is None:
        raise ValueError("SHARD_REGISTRY est activé mais aucune clé de fragment n'est fournie")
    return {
        "registry_flush_every": int(config.get("REGISTRY_FLUSH_EVERY") or 1),
        "registry_flush_seconds": config.get("REGISTRY_FLUSH_SECONDS"),
        "registry_shard_key": shard_key if config.get("SHARD_REGISTRY") else None,
        "write_batch_rows": config.get("WRITE_BATCH_ROWS"),
        "write_batch_queries": config.get("WRITE_BATCH_QUERIES"),
        # Les téléchargements n'ajoutent jamais de colonne (allow_new_columns absent)
        "update_options": {"compact_after_update": bool(config.get("COMPACT_AFTER_UPDATE", False))},
        "ducklake_options": config.get("DUCKLAKE_OPTIONS"),
        "run_id": env.get("WORKFLOW_ID") or None,
    }
