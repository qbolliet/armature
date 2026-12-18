"""Tests des datasets Kedro et de la poignée paresseuse ``DuckLakeTable``.

La poignée est éprouvée sur un vrai catalogue DuckLake fichier (fabrique de
connecteurs de ``conftest``) : connexion à la demande, lecture à paramètres liés,
existence, ajout de colonnes, upsert sans connexion ouverte. Les datasets sont éprouvés
sans aucune connexion : instanciation, chargement d'une poignée, refus d'un DataFrame ou
d'une autre table. Le dataset des registres de fraîcheur, qui n'a besoin d'aucun extra,
est éprouvé par ``test_registry_dataset.py``.
"""

from __future__ import annotations

import pickle

import pandas as pd
import pytest
from kedro.io import DatasetError

from armature.kedro.datasets import (
    DuckLakeCatalogsDataset,
    DuckLakeTableDataset,
    ServingCatalogDataset,
)
from armature.ducklake import (
    CheckedConnectorFactory,
    DuckLakeLocation,
    DuckLakeTable,
    FileConnectorFactory,
    MissingCredentialsError,
    connector_factory_for,
)
from armature.serving import ServingCatalog

# Tests propres à l'extra `ducklake`
pytestmark = pytest.mark.ducklake

LOCATION = {
    "dbname": "models", "catalog_alias": "models", "schema": "indicators",
    "bucket": "b", "data_path": "example/datasets/models/",
}
CREDENTIALS = {
    "postgres": {"host": "", "port": "5432", "user": "", "password": ""},
    "s3": {"endpoint": "minio.example", "access_key_id": "", "secret_access_key": ""},
}


class _ExplodingFactory:
    """Fabrique qui échoue si on l'appelle : prouve qu'aucune connexion n'est tentée."""

    def __call__(self, *args, **kwargs):
        raise AssertionError("connection attempted")


# ── Poignée paresseuse sur un catalogue fichier ──────────────────────────────


@pytest.fixture
def lazy_table(file_connectors) -> DuckLakeTable:
    location = DuckLakeLocation(**{**LOCATION, "schema": "s1"})
    return DuckLakeTable.lazy(location, {}, {}, connector_factory=file_connectors)


def _frame() -> pd.DataFrame:
    return pd.DataFrame({"region": ["north", "east", "south"], "item": ["01", "02", "03"],
                         "R2": [0.1, 0.2, 0.3]})


def test_lazy_handle_connects_on_demand(lazy_table: DuckLakeTable) -> None:
    """Sans connexion ouverte, chaque opération ouvre (puis ferme) la sienne."""
    assert lazy_table.conn is None
    assert lazy_table.exists() is False
    assert lazy_table.upsert(_frame(), ["region", "item"]) is True
    assert lazy_table.conn is None
    assert lazy_table.exists() is True
    result = lazy_table.query(
        f"SELECT region, R2 FROM {lazy_table.qualified_name} WHERE R2 > ? ORDER BY region",
        [0.15],
    )
    assert result["region"].tolist() == ["east", "south"]


def test_connect_binds_one_connection_for_the_block(lazy_table: DuckLakeTable) -> None:
    """Dans ``connect()``, toutes les opérations partagent la même connexion."""
    lazy_table.upsert(_frame(), ["region", "item"])
    with lazy_table.connect() as conn:
        assert lazy_table.conn is conn
        assert lazy_table.exists()
        assert len(lazy_table.query(f"SELECT * FROM {lazy_table.qualified_name}")) == 3
    assert lazy_table.conn is None


def test_add_missing_columns_adds_a_new_metric_without_rows(lazy_table: DuckLakeTable) -> None:
    lazy_table.upsert(_frame(), ["region", "item"])
    added = lazy_table.add_missing_columns(_frame().assign(MAE=0.5, R2=0.0))
    assert added == ["MAE"]
    result = lazy_table.query(f"SELECT * FROM {lazy_table.qualified_name} ORDER BY region")
    assert "MAE" in result.columns and result["MAE"].isna().all()
    # Valeurs existantes intactes, deuxième appel sans effet
    assert result["R2"].tolist() == [0.2, 0.1, 0.3]
    assert lazy_table.add_missing_columns(_frame().assign(MAE=0.5)) == []


def test_add_missing_columns_on_a_missing_table_is_a_no_op(lazy_table: DuckLakeTable) -> None:
    assert lazy_table.add_missing_columns(_frame()) == []
    assert lazy_table.exists() is False


def test_borrowed_connection_is_never_closed(ducklake_conn) -> None:
    """Mode historique : la connexion de l'appelant est utilisée telle quelle."""
    conn, alias = ducklake_conn
    table = DuckLakeTable(conn, alias, "s1")
    with table.connect() as session:
        assert session is conn
    assert table.conn is conn
    assert table.qualified_name == f'"{alias}"."s1"."fact_table"'


def test_missing_credentials_fail_before_any_connection() -> None:
    table = DuckLakeTableDataset(location=LOCATION, credentials=CREDENTIALS).load()
    with pytest.raises(MissingCredentialsError, match=r"^PGHOST is not set"):
        table.exists()
    complete = {**CREDENTIALS, "postgres": {"host": "h", "port": "1", "user": "u", "password": "p"}}
    table = DuckLakeTableDataset(location=LOCATION, credentials=complete).load()
    with pytest.raises(MissingCredentialsError, match=r"^AWS_ACCESS_KEY_ID is not set"):
        with table.connect():
            pass


# ── DuckLakeTableDataset ─────────────────────────────────────────────────────


def test_table_dataset_loads_a_lazy_handle_without_connecting(monkeypatch) -> None:
    import armature.ducklake.connector as ducklake

    monkeypatch.setattr(ducklake, "build_connector", _ExplodingFactory())
    dataset = DuckLakeTableDataset(location=LOCATION, credentials=CREDENTIALS)
    handle = dataset.load()
    assert isinstance(handle, DuckLakeTable) and handle.conn is None
    assert handle.location == DuckLakeLocation(**LOCATION)
    assert handle.qualified_name == '"models"."indicators"."fact_table"'


def test_table_dataset_saves_its_own_handle_only() -> None:
    dataset = DuckLakeTableDataset(location=LOCATION, credentials=CREDENTIALS)
    dataset.save(dataset.load())
    other = DuckLakeTableDataset(location={**LOCATION, "schema": "test_indicators"}).load()
    with pytest.raises(DatasetError, match="returned for the dataset"):
        dataset.save(other)


def test_table_dataset_refuses_a_dataframe() -> None:
    dataset = DuckLakeTableDataset(location=LOCATION)
    with pytest.raises(DatasetError, match="refuses a DataFrame"):
        dataset.save(_frame())


def test_table_dataset_describe_never_shows_credentials() -> None:
    secret = {**CREDENTIALS, "postgres": {"host": "h", "password": "s3cr3t"}}
    description = str(DuckLakeTableDataset(location=LOCATION, credentials=secret))
    assert "indicators" in description and "s3cr3t" not in description


def test_table_dataset_rejects_an_invalid_location() -> None:
    with pytest.raises(DatasetError, match="Invalid DuckLake location"):
        DuckLakeTableDataset(location={"dbname": "x"})


# ── ServingCatalogDataset ────────────────────────────────────────────────────


SERVING = {"dbname": "serving", "catalog_alias": "serving", "schema": "dashboard",
           "bucket": "b", "data_path": "example/datasets/serving/"}


def test_serving_dataset_loads_a_handle_with_its_sources() -> None:
    dataset = ServingCatalogDataset(
        location=SERVING, sources={"models": LOCATION}, credentials=CREDENTIALS
    )
    catalog = dataset.load()
    assert isinstance(catalog, ServingCatalog)
    assert catalog.location.schema == "dashboard"
    assert catalog.sources == {"models": DuckLakeLocation(**LOCATION)}
    with pytest.raises(MissingCredentialsError, match=r"^PGHOST is not set"):
        with catalog.connect():
            pass


def test_serving_dataset_checks_identity() -> None:
    dataset = ServingCatalogDataset(location=SERVING)
    dataset.save(dataset.load())
    other = ServingCatalogDataset(location={**SERVING, "schema": "staging_published"}).load()
    with pytest.raises(DatasetError, match="returned for the dataset"):
        dataset.save(other)
    with pytest.raises(DatasetError, match="expects a ServingCatalog"):
        dataset.save(_frame())


# ── Fabrique des poignées écrites ────────────────────────────────────────────

CATALOG_LOCATION = DuckLakeLocation(**LOCATION)


def test_connector_factory_follows_the_credentials(tmp_path) -> None:
    assert isinstance(connector_factory_for({"postgres": {}, "s3": {}}), CheckedConnectorFactory)
    factory = connector_factory_for({"file_root": str(tmp_path)})
    assert factory == pickle.loads(pickle.dumps(factory)) == FileConnectorFactory(str(tmp_path))
    catalogs = DuckLakeCatalogsDataset(credentials={"file_root": str(tmp_path)}).load()
    handle = catalogs.table(CATALOG_LOCATION)
    assert handle.location == CATALOG_LOCATION and handle.connector_factory == factory
    with pytest.raises(DatasetError):
        DuckLakeCatalogsDataset().save(catalogs)


def test_file_catalogs_are_written_and_read_back(tmp_path) -> None:
    catalogs = DuckLakeCatalogsDataset(credentials={"file_root": str(tmp_path)}).load()
    handle = catalogs.table(CATALOG_LOCATION)
    handle.upsert(pd.DataFrame({"region": ["north", "south"], "score": [0.1, 0.2]}), ["region"])
    assert handle.exists()
    assert len(handle.query(f"SELECT * FROM {handle.qualified_name}")) == 2
    assert (tmp_path / "models.sqlite").exists()
