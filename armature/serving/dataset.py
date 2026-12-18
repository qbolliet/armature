"""Datasets at the data contract, published next to the flat serving tables.

A flat serving table is one table of the serving schema, read by whatever
knows its columns. A **dataset at the contract** is self-described, so that a
generic reader (a shared read API, a BI tool) can query and display it
without knowing the project: one DuckLake schema per dataset, holding exactly
three tables written by ``dt-ducklake-manager``:

* ``fact_table`` — the rows, sorted (DuckLake ``SORTED BY``) on the primary key;
* ``metadata`` — one row per column: label, physical SQL type, primary key,
  categorical status, hierarchy (``parent_name``), code → label link
  (``label_for``: the label column names the code column whose values it
  labels, so a code may have one label column per language), unit, display
  format, family, description and default aggregation;
* ``dataset_metadata`` — one row: title, description, provenance, date of the
  last successful write (``updated_at``, UTC) and sort key.

A dataset is declared in the serving parameters (``DATASETS.<schema>``):

.. code-block:: yaml

    DATASETS:
      scores_by_region:
        SQL: SELECT region, region_label_fr, region_label_en, score FROM $scores
        PRIMARY_KEY: [region]
        LABEL: Scores by region
        DESCRIPTION: Last score of every region
        SOURCE_LABEL: Scoring pipeline
        COLUMNS:
          region: {LABEL: Region, CATEGORICAL: true}
          region_label_fr: {LABEL: Région (FR), LABEL_FOR: region}
          region_label_en: {LABEL: Region (EN), LABEL_FOR: region}
          score: {LABEL: Score, TYPE: DOUBLE, FORMAT: ".2f", AGGREGATION: AVG}

``SQL`` is a template rendered like those of the flat tables; ``SOURCE`` names
instead a flat table of the same publication. :func:`dataset_declaration_errors`
checks the declarations without any connection (``config-check``). At
publication, :func:`write_dataset` checks that the query produces exactly the
declared columns (and their types, when declared) and that the primary key
holds no duplicate, then rewrites the three tables inside the transaction of
the caller; :func:`audit_dataset` audits the result (primary key uniqueness,
code → label dependency, metadata consistent with the table) before
``COMMIT``. A reader therefore never sees a half-published dataset, and
``updated_at`` only moves forward with a publication that succeeded.

The whole dataset is read in memory and rewritten at every publication.
"""
# Importation des modules
from __future__ import annotations
# Modules de base
from dataclasses import dataclass, field
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

# Modules du package
from armature.extras import requires_extra

# Tables d'un jeu au contrat, dans l'ordre de leur écriture
FACT_TABLE = "fact_table"
METADATA_TABLE = "metadata"
DATASET_METADATA_TABLE = "dataset_metadata"
CONTRACT_TABLES = (METADATA_TABLE, FACT_TABLE, DATASET_METADATA_TABLE)

# Clés d'une déclaration de jeu
DATASET_KEYS = frozenset({"SQL", "SOURCE", "PRIMARY_KEY", "COLUMNS", "LABEL", "DESCRIPTION", "SOURCE_LABEL"})
# Clés d'une colonne -> champ de la table `metadata`
COLUMN_METADATA_KEYS = {
    "LABEL": "label",
    "PARENT": "parent_name",
    "LABEL_FOR": "label_for",
    "UNIT": "unit",
    "FORMAT": "display_format",
    "FAMILY": "family",
    "DESCRIPTION": "description",
    "AGGREGATION": "default_aggregation",
}
# Clés d'une colonne sans champ propre : type attendu, statut catégoriel forcé
COLUMN_KEYS = frozenset(COLUMN_METADATA_KEYS) | {"TYPE", "CATEGORICAL"}
# Agrégations par défaut admises par le contrat de données
AGGREGATIONS = frozenset({"SUM", "AVG", "MIN", "MAX", "COUNT", "MEDIAN", "MODE"})
# Gravités d'une anomalie d'audit qui annulent la publication
BLOCKING_SEVERITIES = ("high", "critical")


# Fonction de test d'un identifiant SQL simple
def _plain_identifier(value: Any) -> bool:
    """Tell whether a value is a plain SQL identifier (letters, digits, ``_``)."""
    return isinstance(value, str) and value.isidentifier() and value.isascii()


# Fonction de citation d'un identifiant SQL
def _quote(identifier: str) -> str:
    """Quote a SQL identifier (double quotes escaped)."""
    return '"' + str(identifier).replace('"', '""') + '"'


# Colonne déclarée d'un jeu
@dataclass(frozen=True)
class DatasetColumn:
    """A declared column of a dataset and its metadata.

    Attributes:
        name: Column name, as produced by the query.
        metadata: Fields of the ``metadata`` table (``label``, ``unit``,
            ``display_format``…), only those declared.
        sql_type: Expected DuckDB type, checked at publication when given.
        categorical: Forced categorical status; inferred from the data when
            ``None``.

    Examples:
        >>> DatasetColumn.of("score", {"LABEL": "Score", "FORMAT": ".2f"}).metadata
        {'label': 'Score', 'display_format': '.2f'}
    """

    name: str
    metadata: Mapping[str, str] = field(default_factory=dict)
    sql_type: Optional[str] = None
    categorical: Optional[bool] = None

    # Constructeur depuis une déclaration
    @classmethod
    def of(cls, name: str, declaration: Optional[Mapping[str, Any]]) -> "DatasetColumn":
        """Build a column from its declaration (``COLUMNS.<name>``).

        Args:
            name: Column name.
            declaration: Keys of :data:`COLUMN_KEYS`; ``None`` for a column
                without metadata (its label is its name).

        Returns:
            The column.
        """
        declaration = declaration or {}
        metadata = {
            field_name: str(declaration[key])
            for key, field_name in COLUMN_METADATA_KEYS.items()
            if declaration.get(key) is not None
        }
        if "default_aggregation" in metadata:
            metadata["default_aggregation"] = metadata["default_aggregation"].upper()
        kind = declaration.get("TYPE")
        categorical = declaration.get("CATEGORICAL")
        return cls(
            name=name,
            metadata=metadata,
            sql_type=str(kind).upper() if kind is not None else None,
            categorical=bool(categorical) if categorical is not None else None,
        )


# Jeu au contrat prêt à publier
@dataclass(frozen=True)
class DatasetSpec:
    """A dataset at the contract: rendered query, key, columns and description.

    Attributes:
        name: Schema of the dataset in the serving catalog.
        sql: Rendered ``SELECT`` query producing the rows.
        primary_key: Columns of the logical key (also the sort key).
        columns: Declared columns, in declaration order.
        label: Title of the dataset.
        description: Description of the dataset.
        source: Provenance of the dataset (pipeline, model).

    Examples:
        >>> spec = DatasetSpec("d", "SELECT 1 AS k, 'a' AS k_label", ("k",),
        ...                    (DatasetColumn("k"), DatasetColumn("k_label", {"label_for": "k"})), "D")
        >>> spec.value_labels
        {'k_label': 'k'}
    """

    name: str
    sql: str
    primary_key: Sequence[str]
    columns: Sequence[DatasetColumn]
    label: str
    description: Optional[str] = None
    source: Optional[str] = None

    # Propriété : hiérarchie des colonnes (enfant -> parent)
    @property
    def hierarchies(self) -> Dict[str, str]:
        """Child column → parent column, from the ``PARENT`` declarations."""
        return {column.name: column.metadata["parent_name"] for column in self.columns if "parent_name" in column.metadata}

    # Propriété : liens code -> libellé (colonne de libellés -> colonne de code)
    @property
    def value_labels(self) -> Dict[str, str]:
        """Label column → code column, from the ``LABEL_FOR`` declarations."""
        return {column.name: column.metadata["label_for"] for column in self.columns if "label_for" in column.metadata}

    # Propriété : statuts catégoriels forcés
    @property
    def categorical_overrides(self) -> Dict[str, bool]:
        """Column → forced categorical status, for the declared ones."""
        return {column.name: column.categorical for column in self.columns if column.categorical is not None}

    # Propriété : métadonnées de colonnes transmises au constructeur des tables
    @property
    def column_metadata(self) -> Dict[str, Dict[str, str]]:
        """Column → fields of ``metadata``; the label defaults to the column name.

        The hierarchy and the code → label links are passed separately to the
        builder, which writes them; they are left out here.
        """
        return {
            column.name: {
                "label": column.name,
                **{key: value for key, value in column.metadata.items() if key not in ("parent_name", "label_for")},
            }
            for column in self.columns
        }


# Exception levée par une déclaration ou un résultat non conforme
class DatasetContractError(ValueError):
    """Raised when a dataset breaks its declaration or the data contract."""


# Fonction de contrôle des colonnes d'une déclaration
def _column_errors(where: str, columns: Mapping[str, Any]) -> List[str]:
    """Check the declared columns: keys, aggregation, hierarchy and label links."""
    errors: List[str] = []
    for name, column in columns.items():
        if not _plain_identifier(name):
            errors.append(f"{where}.COLUMNS: invalid column name {name!r} (letters, digits and _)")
            continue
        if column is None:
            continue
        if not isinstance(column, Mapping):
            errors.append(f"{where}.COLUMNS.{name}: a mapping is expected")
            continue
        for key in sorted(set(column) - COLUMN_KEYS):
            errors.append(f"{where}.COLUMNS.{name}: unknown key {key} (expected among {sorted(COLUMN_KEYS)})")
        aggregation = column.get("AGGREGATION")
        if aggregation is not None and str(aggregation).upper() not in AGGREGATIONS:
            errors.append(f"{where}.COLUMNS.{name}.AGGREGATION: {aggregation} (expected one of {sorted(AGGREGATIONS)})")
        if column.get("CATEGORICAL") is not None and not isinstance(column["CATEGORICAL"], bool):
            errors.append(f"{where}.COLUMNS.{name}.CATEGORICAL: true or false expected")
        for key in ("PARENT", "LABEL_FOR"):
            target = column.get(key)
            if target is None:
                continue
            if target == name:
                errors.append(f"{where}.COLUMNS.{name}.{key}: a column cannot point to itself")
            elif target not in columns:
                errors.append(f"{where}.COLUMNS.{name}.{key}: undeclared column {target}")
        target = column.get("LABEL_FOR")
        if target in columns and isinstance(columns[target], Mapping) and columns[target].get("LABEL_FOR"):
            errors.append(f"{where}.COLUMNS.{name}.LABEL_FOR: {target} is itself a label column")

    # Hiérarchie : une forêt, sans cycle
    parents = {
        name: column["PARENT"] for name, column in columns.items()
        if isinstance(column, Mapping) and column.get("PARENT") in columns and column.get("PARENT") != name
    }
    for start in parents:
        seen, current = {start}, parents[start]
        while current in parents:
            if current in seen:
                errors.append(f"{where}.COLUMNS: cycle in the PARENT hierarchy through {start}")
                break
            seen.add(current)
            current = parents[current]
    return errors


# Fonction de contrôle des déclarations de jeux
def dataset_declaration_errors(
    datasets: Optional[Mapping[str, Any]],
    *,
    tables: Optional[Mapping[str, Any]] = None,
    reserved_schemas: Sequence[str] = (),
) -> List[str]:
    """Check the dataset declarations of the serving parameters, without connection.

    Args:
        datasets: ``DATASETS`` block: schema → declaration; ``None`` or empty
            when the project publishes no dataset.
        tables: Flat tables of the same publication (``TABLES``), which a
            ``SOURCE`` may name; a dataset may not share their names.
        reserved_schemas: Schemas a dataset may not take (that of the flat
            tables).

    Returns:
        One message per error, prefixed with ``DATASETS.<schema>``.

    Examples:
        >>> dataset_declaration_errors({"d": {"SQL": "SELECT 1 AS k", "PRIMARY_KEY": ["k"],
        ...                                   "LABEL": "D", "COLUMNS": {"k": None}}})
        []
        >>> dataset_declaration_errors({"d": {"SQL": "SELECT 1 AS k", "PRIMARY_KEY": ["x"],
        ...                                   "LABEL": "D", "COLUMNS": {"k": None}}})
        ['DATASETS.d.PRIMARY_KEY: undeclared column x']
    """
    if not datasets:
        return []
    if not isinstance(datasets, Mapping):
        return ["DATASETS: a mapping schema -> declaration is expected"]
    tables = tables or {}
    errors: List[str] = []
    for name, declaration in datasets.items():
        where = f"DATASETS.{name}"
        if not _plain_identifier(name):
            errors.append(f"{where}: invalid schema name (letters, digits and _)")
            continue
        if name in reserved_schemas:
            errors.append(f"{where}: schema reserved for the flat tables")
        if name in tables:
            errors.append(f"{where}: name already taken by a flat table")
        if not isinstance(declaration, Mapping):
            errors.append(f"{where}: a mapping is expected")
            continue
        for key in sorted(set(declaration) - DATASET_KEYS):
            errors.append(f"{where}: unknown key {key} (expected among {sorted(DATASET_KEYS)})")
        if ("SQL" in declaration) == ("SOURCE" in declaration):
            errors.append(f"{where}: exactly one of SQL or SOURCE is expected")
        elif "SOURCE" in declaration and declaration["SOURCE"] not in tables:
            errors.append(f"{where}.SOURCE: {declaration['SOURCE']} is not a flat table of TABLES")
        if not isinstance(declaration.get("LABEL"), str) or not declaration["LABEL"].strip():
            errors.append(f"{where}.LABEL: title of the dataset expected")
        columns = declaration.get("COLUMNS")
        if not isinstance(columns, Mapping) or not columns:
            errors.append(f"{where}.COLUMNS: at least one column expected")
            columns = {}
        else:
            errors.extend(_column_errors(where, columns))
        key = declaration.get("PRIMARY_KEY")
        if not isinstance(key, (list, tuple)) or not key:
            errors.append(f"{where}.PRIMARY_KEY: non-empty list of columns expected")
        else:
            for column in key:
                if column not in columns:
                    errors.append(f"{where}.PRIMARY_KEY: undeclared column {column}")
            if len(set(key)) != len(key):
                errors.append(f"{where}.PRIMARY_KEY: column listed twice")
    return errors


# Fonction de construction des jeux à publier
def build_dataset_specs(
    datasets: Optional[Mapping[str, Mapping[str, Any]]],
    variables: Mapping[str, str],
    table_sql: Callable[[str], str],
) -> List[DatasetSpec]:
    """Render the declared datasets into :class:`DatasetSpec` objects.

    Args:
        datasets: ``DATASETS`` block (see :func:`dataset_declaration_errors`).
        variables: Variables of the SQL templates (sources and fragments).
        table_sql: Flat table name → query reading it (``SOURCE``).

    Returns:
        The datasets, in declaration order.

    Raises:
        DatasetContractError: If a declaration is invalid.
        KeyError: If a template uses an unknown variable.

    Examples:
        >>> specs = build_dataset_specs(
        ...     {"d": {"SOURCE": "t", "PRIMARY_KEY": ["k"], "LABEL": "D", "COLUMNS": {"k": None}}},
        ...     {}, lambda table: f"SELECT * FROM {table}",
        ... )
        >>> specs[0].sql, specs[0].primary_key
        ('SELECT * FROM t', ('k',))
    """
    from string import Template

    if not datasets:
        return []
    sources = {declaration["SOURCE"]: None for declaration in datasets.values() if isinstance(declaration, Mapping) and "SOURCE" in declaration}
    errors = dataset_declaration_errors(datasets, tables=sources)
    if errors:
        raise DatasetContractError("Invalid dataset declarations:\n  " + "\n  ".join(errors))
    specs = []
    for name, declaration in datasets.items():
        sql = (
            table_sql(declaration["SOURCE"]) if "SOURCE" in declaration
            else Template(declaration["SQL"]).substitute(variables)
        )
        specs.append(DatasetSpec(
            name=name,
            sql=sql,
            primary_key=tuple(declaration["PRIMARY_KEY"]),
            columns=tuple(DatasetColumn.of(column, value) for column, value in declaration["COLUMNS"].items()),
            label=declaration["LABEL"],
            description=declaration.get("DESCRIPTION"),
            source=declaration.get("SOURCE_LABEL"),
        ))
    return specs


# Fonction de comparaison des colonnes produites et déclarées
def column_mismatches(spec: DatasetSpec, produced: Sequence[Tuple[str, str]]) -> List[str]:
    """Compare the columns produced by the query with the declared ones.

    Args:
        spec: Declared dataset.
        produced: ``(name, DuckDB type)`` of every column of the query.

    Returns:
        One message per missing, undeclared or differently typed column.

    Examples:
        >>> spec = DatasetSpec("d", "", ("k",), (DatasetColumn("k", sql_type="BIGINT"),), "D")
        >>> column_mismatches(spec, [("k", "INTEGER"), ("x", "DOUBLE")])
        ['column x produced but not declared', 'column k: type INTEGER produced, BIGINT declared']
    """
    types = {name: kind for name, kind in produced}
    declared = {column.name: column for column in spec.columns}
    messages = [f"column {name} declared but not produced" for name in declared if name not in types]
    messages.extend(f"column {name} produced but not declared" for name in types if name not in declared)
    for name, column in declared.items():
        if column.sql_type and name in types and types[name].upper() != column.sql_type:
            messages.append(f"column {name}: type {types[name]} produced, {column.sql_type} declared")
    return messages


# Statistiques d'écriture d'un jeu
@dataclass
class DatasetStats:
    """Outcome of the publication of one dataset.

    Attributes:
        rows: Row count of the fact table.
        seconds: Time spent writing and auditing the dataset.
        columns: Number of columns.
    """

    rows: int = 0
    seconds: float = 0.0
    columns: int = 0

    # Méthode de conversion en métriques (préfixe « serving/datasets/<jeu>/ »)
    def to_metrics(self, name: str) -> Dict[str, float]:
        """Return the MLflow metrics of the dataset.

        Args:
            name: Dataset (schema) name.

        Returns:
            ``serving/datasets/<name>/rows``, ``…/seconds`` and ``…/columns``.

        Examples:
            >>> DatasetStats(rows=2, seconds=0.1, columns=3).to_metrics("d")["serving/datasets/d/rows"]
            2.0
        """
        return {
            f"serving/datasets/{name}/rows": float(self.rows),
            f"serving/datasets/{name}/seconds": float(self.seconds),
            f"serving/datasets/{name}/columns": float(self.columns),
        }


# Fonction d'écriture d'un jeu dans la transaction ouverte
def write_dataset(conn: Any, catalog_alias: str, spec: DatasetSpec) -> DatasetStats:
    """Rewrite the three tables of a dataset inside the open transaction.

    ``build_schema`` of ``dt-ducklake-manager`` opens its own transaction and
    refuses an existing schema: the three public creation methods of its
    builder are called instead, after dropping the previous tables, so that
    the caller's transaction covers every dataset and every flat table.

    Args:
        conn: DuckDB session, inside a transaction, attached to the catalog.
        catalog_alias: Alias of the serving catalog.
        spec: Dataset to write.

    Returns:
        The statistics of the dataset (``seconds`` excludes the audit).

    Raises:
        DatasetContractError: If the produced columns differ from the
            declaration or the primary key holds duplicates.
    """
    start = time.perf_counter()
    query = spec.sql.strip().rstrip(";").strip()
    produced = [(row[0], row[1]) for row in conn.execute(f"DESCRIBE SELECT * FROM ({query})").fetchall()]
    mismatches = column_mismatches(spec, produced)
    if mismatches:
        raise DatasetContractError(f"Dataset '{spec.name}': " + "; ".join(mismatches))

    # Doublons de clé refusés : jamais supprimés en silence
    key = ", ".join(_quote(column) for column in spec.primary_key)
    duplicated = conn.execute(
        f"SELECT count(*) FROM (SELECT {key} FROM ({query}) GROUP BY {key} HAVING count(*) > 1)"
    ).fetchall()[0][0]
    if duplicated:
        raise DatasetContractError(
            f"Dataset '{spec.name}': {duplicated} value(s) of the primary key {list(spec.primary_key)} repeated"
        )

    with requires_extra("ducklake"):
        from dt_ducklake_manager import DuckLakeTablesBuilder

    # Lecture en Arrow : les types (décimaux compris) arrivent intacts au constructeur
    frame = conn.sql(f"SELECT * FROM ({query})").to_arrow_table()
    schema = f"{catalog_alias}.{_quote(spec.name)}"
    conn.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
    for table in CONTRACT_TABLES:
        conn.execute(f"DROP TABLE IF EXISTS {schema}.{_quote(table)}")
    builder = DuckLakeTablesBuilder(
        frame,
        primary_keys=list(spec.primary_key),
        categorical_overrides=spec.categorical_overrides or None,
        hierarchies=spec.hierarchies or None,
        value_labels=spec.value_labels or None,
        connection=conn,
        schema=spec.name,
        catalog_alias=catalog_alias,
        dataset_label=spec.label,
        dataset_description=spec.description,
        dataset_source=spec.source,
    )
    builder.create_duckdb_metadata_table(column_metadata=spec.column_metadata)
    builder.create_duckdb_fact_table(cluster_by=list(spec.primary_key))
    builder.create_duckdb_dataset_metadata_table(cluster_by=list(spec.primary_key))
    _sync_sql_types(conn, schema)
    rows = int(conn.execute(f"SELECT count(*) FROM {schema}.{_quote(FACT_TABLE)}").fetchall()[0][0])
    return DatasetStats(rows=rows, seconds=time.perf_counter() - start, columns=len(produced))


# Fonction d'alignement des types déclarés sur les types physiques
def _sync_sql_types(conn: Any, schema: str) -> None:
    """Record in ``metadata.sql_type`` the physical type of every column.

    The contract states that ``sql_type`` is the type read back from the
    table, parameters included (``DECIMAL(18,3)``), whereas the builder writes
    the type inferred from the data; ``build_schema`` aligns them, the public
    creation methods do not.
    """
    physical = conn.execute(f"DESCRIBE {schema}.{_quote(FACT_TABLE)}").fetchall()
    metadata = f"{schema}.{_quote(METADATA_TABLE)}"
    recorded = dict(conn.execute(f"SELECT name, sql_type FROM {metadata}").fetchall())
    for row in physical:
        name, kind = row[0], row[1]
        if recorded.get(name) not in (None, kind):
            conn.execute(f"UPDATE {metadata} SET sql_type = ? WHERE name = ?", [kind, name])


# Fonction d'audit d'un jeu
def audit_dataset(conn: Any, catalog_alias: str, name: str) -> List[str]:
    """Audit a written dataset with the comprehensive checks of ``dt-ducklake-manager``.

    Args:
        conn: Session in which the dataset is visible (inside the transaction
            that wrote it, before ``COMMIT``).
        catalog_alias: Alias of the serving catalog.
        name: Dataset (schema) name.

    Returns:
        The blocking issues (severity ``high`` or ``critical``), as messages;
        lower severities are not returned.
    """
    with requires_extra("ducklake"):
        from dt_ducklake_manager import DatabaseAuditor, ValidationLevel

    report = DatabaseAuditor(connection=conn, schema=name, catalog_alias=catalog_alias).validate_database(
        ValidationLevel.COMPREHENSIVE
    )
    return [
        f"{issue.severity.value}: {issue.table_name}"
        + (f".{issue.column_name}" if issue.column_name else "")
        + f": {issue.description}"
        for issue in report.issues
        if issue.severity.value in BLOCKING_SEVERITIES
    ]
