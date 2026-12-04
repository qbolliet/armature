"""Fixtures génériques des tests du socle de production (``armature``).

Ces fixtures ne connaissent aucun domaine : S3 simulé, catalogues DuckLake en
fichiers temporaires, magasin MLflow temporaire et un petit entrepôt fictif
(entités x items x directions) publié dans un catalogue de service. Elles ne
dépendent d'aucune fixture du projet, pour que le dossier reste exécutable seul.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any, Callable, Iterator, NamedTuple, Tuple

import numpy as np
import pandas as pd
import pytest

# ──────────────────────────────────────────────────────────────────────
# S3 simulé (moto)
# ──────────────────────────────────────────────────────────────────────

# Nom du bucket de test
BUCKET = "test-bucket"


@pytest.fixture
def aws_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Renseigne les variables d'environnement AWS factices attendues par ``S3Connection``.

    ``statflows.storage.S3Connection`` lit ``os.environ[...]`` dès qu'un argument S3 vaut
    ``None`` : des valeurs factices évitent toute ``KeyError``.
    """
    monkeypatch.setenv("AWS_S3_ENDPOINT", "s3.amazonaws.com")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    # boto3 honore AWS_ENDPOINT_URL (posée sur certaines plateformes, vers MinIO) : les
    # requêtes contourneraient alors le mock moto
    monkeypatch.delenv("AWS_ENDPOINT_URL", raising=False)
    monkeypatch.delenv("AWS_ENDPOINT_URL_S3", raising=False)


@pytest.fixture
def s3_bucket(aws_env: None) -> Iterator[str]:
    """Active le mock S3 de moto et crée un bucket vide.

    Yields:
        Le nom du bucket créé (``"test-bucket"``).
    """
    from moto import mock_aws

    with mock_aws():
        import boto3

        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        yield BUCKET


@pytest.fixture
def s3_client(s3_bucket: str) -> Any:
    """Client boto3 brut sur le bucket moto (préparation et vérification d'objets)."""
    import boto3

    return boto3.client("s3", region_name="us-east-1")


# ──────────────────────────────────────────────────────────────────────
# DuckLake sur catalogues fichiers temporaires
# ──────────────────────────────────────────────────────────────────────


@pytest.fixture
def ducklake_conn(tmp_path: Path) -> Iterator[Tuple[Any, str]]:
    """Connexion DuckDB avec un catalogue DuckLake ``.ducklake`` en fichier temporaire.

    Reproduit le montage d'une session (``duckdb.connect(":memory:")`` +
    ``INSTALL/LOAD ducklake`` + ``ATTACH 'ducklake:...'``) sans passer par le connecteur
    externe. Test sauté si l'extension ``ducklake`` ou ``dt_ducklake_manager`` manque.

    Yields:
        Tuple ``(conn, catalog_alias)`` ; la connexion est positionnée sur ``db.main``
        et le schéma ``s1`` est déjà créé.
    """
    pytest.importorskip("dt_ducklake_manager")
    import duckdb

    catalog_path = tmp_path / "catalog.ducklake"
    data_path = tmp_path / "data"
    data_path.mkdir()

    conn = duckdb.connect(":memory:")
    try:
        conn.execute("INSTALL ducklake")
        conn.execute("LOAD ducklake")
    except duckdb.Error as exc:  # extension indisponible hors ligne
        conn.close()
        pytest.skip(f"extension duckdb 'ducklake' indisponible : {exc}")

    catalog_alias = "db"
    conn.execute(
        f"ATTACH 'ducklake:{catalog_path.as_posix()}' AS {catalog_alias} "
        f"(DATA_PATH '{data_path.as_posix()}')"
    )
    conn.execute(f"CREATE SCHEMA IF NOT EXISTS {catalog_alias}.s1")
    conn.execute(f"USE {catalog_alias}.main")

    try:
        yield conn, catalog_alias
    finally:
        with contextlib.suppress(Exception):
            conn.close()


def file_connector_factory(root: Path) -> Callable[..., Any]:
    """Fabrique de connecteurs DuckLake FICHIERS, même signature que ``build_connector``.

    Un catalogue par ``dbname`` (``<root>/<dbname>.ducklake``), inlining désactivé pour
    que chaque écriture produise des fichiers Parquet (partitionnement observable).
    """
    from dt_ducklake_manager import DuckLakeConnector

    def factory(location, pg, s3, *, create_db_if_missing=True, read_only=False):
        return DuckLakeConnector(
            catalog_path=str(root / f"{location.dbname}.ducklake"),
            data_path=str(root / f"{location.dbname}_data"),
            catalog_alias=location.catalog_alias,
            schema=location.schema,
            read_only=read_only,
            data_inlining_row_limit=0,
        )

    return factory


@pytest.fixture
def file_connectors(tmp_path: Path) -> Callable[..., Any]:
    """Fabrique de connecteurs DuckLake fichiers sous le dossier temporaire du test."""
    return file_connector_factory(tmp_path)


# ──────────────────────────────────────────────────────────────────────
# Entrepôt fictif et catalogue de service
# ──────────────────────────────────────────────────────────────────────

# Grille de l'entrepôt fictif : deux années, trois entités, quatre items, deux
# directions et deux mesures (dont une écartée par les requêtes de service)
WAREHOUSE_PERIODS = ("2019", "2023")
WAREHOUSE_ENTITIES = ("E1", "E2", "E3")
WAREHOUSE_ITEMS = ("I1", "I2", "I3", "I4")
WAREHOUSE_DIRECTIONS = (1, 2)
WAREHOUSE_MEASURES = ("value", "volume")
# Clés primaires de la table de faits de l'entrepôt
WAREHOUSE_KEYS = ["TIME_PERIOD", "entity", "item", "direction", "measure"]


class ServingWorld(NamedTuple):
    """Catalogue de service attaché à un entrepôt fictif.

    Attributes:
        catalog: Catalogue de service (session d'écriture et sources attachées).
        source: Nom qualifié cité de la table de faits de l'entrepôt.
        location: Emplacement du catalogue de service.
        factory: Fabrique de connecteurs fichiers des deux catalogues.
        root: Répertoire des catalogues fichiers.
    """

    catalog: Any
    source: str
    location: Any
    factory: Callable[..., Any]
    root: Path


def warehouse_frame(rng: np.random.Generator) -> pd.DataFrame:
    """Table de faits de l'entrepôt fictif : une valeur ``score`` par cellule de la grille."""
    rows = [
        (period, entity, item, direction, measure)
        for period in WAREHOUSE_PERIODS
        for entity in WAREHOUSE_ENTITIES
        for item in WAREHOUSE_ITEMS
        for direction in WAREHOUSE_DIRECTIONS
        for measure in WAREHOUSE_MEASURES
    ]
    df = pd.DataFrame(rows, columns=WAREHOUSE_KEYS)
    df["score"] = rng.uniform(0.1, 1.0, len(df))
    return df


def build_serving_world(root: Path) -> ServingWorld:
    """Écrit l'entrepôt fictif et renvoie le catalogue de service qui le lit.

    Args:
        root: Répertoire des catalogues fichiers.

    Returns:
        Le monde de service prêt à publier.
    """
    pytest.importorskip("dt_ducklake_manager")
    from statflows.storage.ducklake.tables import write_dataframe

    from armature.ducklake import DuckLakeLocation
    from armature.serving import ServingCatalog

    source = DuckLakeLocation(
        dbname="warehouse", catalog_alias="warehouse", schema="facts",
        bucket="bucket", data_path="project/datasets/warehouse",
    )
    serving = DuckLakeLocation(
        dbname="serving", catalog_alias="serving", schema="dashboard",
        bucket="bucket", data_path="project/datasets/serving",
    )
    factory = file_connector_factory(root)
    conn = factory(source, None, None).connect()
    try:
        write_dataframe(
            conn, warehouse_frame(np.random.default_rng(0)), WAREHOUSE_KEYS,
            catalog_alias=source.catalog_alias, schema=source.schema,
        )
    finally:
        conn.close()

    catalog = ServingCatalog(serving, None, None, {"warehouse": source}, connector_factory=factory)
    qualified = f'{source.catalog_alias}."{source.schema}"."{source.table}"'
    return ServingWorld(catalog, qualified, serving, factory, root)


@pytest.fixture
def serving_world(tmp_path: Path) -> ServingWorld:
    """Entrepôt fictif et catalogue de service sur catalogues fichiers temporaires."""
    return build_serving_world(tmp_path)


# ──────────────────────────────────────────────────────────────────────
# Suivi d'exécution (MLflow)
# ──────────────────────────────────────────────────────────────────────


@pytest.fixture
def mlflow_uri(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """URI d'un magasin MLflow ``file:`` temporaire.

    MLflow 3.15 met le magasin fichier en mode maintenance et le refuse sans
    ``MLFLOW_ALLOW_FILE_STORE=true`` : la variable est posée pour la durée du test.
    """
    pytest.importorskip("mlflow")
    monkeypatch.setenv("MLFLOW_ALLOW_FILE_STORE", "true")
    return (tmp_path / "mlruns").as_uri()


@pytest.fixture(autouse=True)
def _no_ambient_mlflow_server(monkeypatch: pytest.MonkeyPatch) -> None:
    """Empêche tout test de ce dossier d'écrire sur un serveur MLflow ambiant.

    ``get_tracker`` donne priorité à ``MLFLOW_TRACKING_URI`` (convention MLflow) : sur une
    plateforme partagée, la variable pointe vers le serveur de l'équipe. Les tests qui
    ouvrent des runs posent explicitement l'URI d'un magasin temporaire.
    """
    for name in ("MLFLOW_TRACKING_URI", "MLFLOW_TRACKING_USERNAME", "MLFLOW_TRACKING_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
