"""Fixtures génériques des tests du socle de production (``armature``).

Ces fixtures ne connaissent aucun domaine : S3 simulé, catalogues DuckLake en
fichiers temporaires, magasin MLflow temporaire et un petit entrepôt fictif
(entités x items x directions) publié dans un catalogue de service. Elles ne
dépendent d'aucun projet : la suite s'exécute seule.
"""

from __future__ import annotations

import contextlib
import importlib.util
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, NamedTuple, Optional, Tuple

import numpy as np
import pandas as pd
import pytest

# Désactivation de la télémétrie Kedro : aucun appel réseau ni invite pendant les tests
os.environ.setdefault("KEDRO_DISABLE_TELEMETRY", "true")
# Silence de l'indication d'agent affichée par MLflow à son import
os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")

# ──────────────────────────────────────────────────────────────────────
# Tests propres à un extra
# ──────────────────────────────────────────────────────────────────────

# Extra de chaque marqueur -> paquet dont la présence signale son installation
EXTRA_PACKAGES = {"ducklake": "dt_ducklake_manager", "downloads": "statflows"}
# Fixtures ouvrant un catalogue DuckLake : leurs tests reçoivent le marqueur `ducklake`
DUCKLAKE_FIXTURES = {"ducklake_conn", "file_connectors", "serving_world"}


def pytest_collection_modifyitems(items: List[pytest.Item]) -> None:
    """Marque les tests des fixtures DuckLake et saute ceux dont l'extra n'est pas installé."""
    missing = {marker for marker, package in EXTRA_PACKAGES.items() if importlib.util.find_spec(package) is None}
    for item in items:
        if DUCKLAKE_FIXTURES.intersection(getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.ducklake)
        for marker in missing:
            if item.get_closest_marker(marker):
                item.add_marker(pytest.mark.skip(reason=f"extra `{marker}` absent"))


# ──────────────────────────────────────────────────────────────────────
# S3 simulé (moto)
# ──────────────────────────────────────────────────────────────────────

# Nom du bucket de test
BUCKET = "test-bucket"


@pytest.fixture
def aws_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Renseigne des variables d'environnement AWS factices.

    Le stockage JSON des registres (celui du socle comme celui de ``statflows``) lit ces
    variables dès qu'un argument S3 est absent, et lève une ``KeyError`` sans elles.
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
    externe. Test sauté si l'extra ``ducklake`` ou l'extension DuckDB manque.

    Yields:
        Tuple ``(conn, catalog_alias)`` ; la connexion est positionnée sur ``db.main``
        et le schéma ``s1`` est déjà créé.
    """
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
    from dt_ducklake_manager.tables import write_dataframe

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


# ──────────────────────────────────────────────────────────────────────
# Projet Kedro de configuration (chargement hors session)
# ──────────────────────────────────────────────────────────────────────

# Paquet du projet de configuration : nom propre aux tests, jamais installé
CONFIG_PACKAGE = "configtoy"

# Fichiers de configuration du projet, par chemin relatif à `conf/`
CONFIG_FILES: Dict[str, str] = {
    "base/parameters_model.yml": """\
model:
  LOCATION: {dbname: model, schema: scores}
  REGIONS: [north, south, east]
""",
    "base/parameters_runtime.yml": """\
runtime:
  N_JOBS: 0
  WEEKLY_DAY: 5
""",
    "base/parameters_serving.yml": """\
serving:
  SCHEMA: dashboard
""",
    "base/parameters_maintenance.yml": """\
maintenance:
  CATALOGS:
    - {dbname: warehouse, catalog_alias: warehouse, bucket: example-bucket, data_path: example/datasets/warehouse}
  ONLY_TABLES_WRITTEN_WITHIN_HOURS: 24
  DELETE_RATIO_THRESHOLD: 0.1
  WEEKLY_DAY: 6
  TIMEZONE: UTC
  SNAPSHOT_RETENTION_DAYS: 7
  MAX_SNAPSHOT_RETENTION_DAYS: 35
  CLEANUP_OLDER_THAN_DAYS: 7
  MAX_FILES_PER_TABLE: 2000
  DATA_INLINING_ROW_LIMIT: 1000
  PARTITIONS: {}
  STALE_RUNS: {ENABLED: true, MIN_AGE_MINUTES: 10}
  BACKUP:
    ENABLED: true
    WEEKLY_DAY: 6
    PATH_TEMPLATE: "example/backups/postgres/{dbname}/{date}.sql.gz"
    RETENTION: 4
""",
    "base/credentials.yml": """\
ducklake_postgres:
  host: ${oc.env:PGHOST,""}
  port: ${oc.env:PGPORT,"5432"}
  user: ${oc.env:PGUSER,""}
  password: ${oc.env:PGPASSWORD,""}
s3:
  endpoint: ${oc.env:AWS_S3_ENDPOINT,"s3.example.org"}
  access_key_id: ${oc.env:AWS_ACCESS_KEY_ID,""}
  secret_access_key: ${oc.env:AWS_SECRET_ACCESS_KEY,""}
  session_token: ${oc.env:AWS_SESSION_TOKEN,null}
ducklake:
  postgres: ${ducklake_postgres}
  s3: ${s3}
""",
    "base/mlflow.yml": """\
server:
  mlflow_tracking_uri: ${configtoy.env:MLFLOW_TRACKING_URI,null}
tracking:
  disable_tracking:
    pipelines: []
  experiment:
    name: ${configtoy.env:MLFLOW_EXPERIMENT_NAME,configtoy-local}
    restore_if_deleted: true
  run:
    id: null
    name: ${configtoy.env:WORKFLOW_ID,local}
    nested: true
""",
    # Environnement local vide : rien ne surcharge la base
    "local/.gitkeep": "",
    # Surcharge sans effet : même valeur que la base
    "cloud/parameters_runtime.yml": "runtime:\n  N_JOBS: 0\n",
    # Surcharge partielle d'un bloc et remplacement d'une liste
    "staging/parameters_model.yml": """\
model:
  LOCATION: {dbname: staging_model}
  REGIONS: [north]
""",
    "staging/parameters_serving.yml": "serving:\n  SCHEMA: staging_published\n",
}


@pytest.fixture(scope="session")
def config_project(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """Projet Kedro minimal dont la configuration est lue hors session Kedro.

    Le projet déclare ses réglages par ``project_settings`` (fusion « soft »,
    résolveurs ``configtoy.env`` et ``configtoy.test_root``), sa source de
    configuration ``conf/`` et les environnements ``base``, ``local``, ``cloud`` et
    ``staging``. Son dossier est placé sur ``sys.path`` le temps de la session de tests.

    Returns:
        Le nom du paquet du projet, à passer en ``package=`` aux fonctions de
        chargement de la configuration.
    """
    # Réglages d'un projet : fournis par l'extra `mlflow`
    pytest.importorskip("kedro_mlflow")
    root = tmp_path_factory.mktemp("config_project")
    (root / "pyproject.toml").write_text(
        f'[tool.kedro]\npackage_name = "{CONFIG_PACKAGE}"\nproject_name = "{CONFIG_PACKAGE}"\n'
        'kedro_init_version = "1.6.0"\nsource_dir = "."\n',
        encoding="utf-8",
    )
    package = root / CONFIG_PACKAGE
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "settings.py").write_text(
        "from armature.kedro.settings import project_settings\n\n"
        f'_SETTINGS = project_settings("{CONFIG_PACKAGE}", test_root_env="CONFIGTOY_TEST_ROOT", conf_source="conf")\n'
        "CONF_SOURCE = _SETTINGS.conf_source\n"
        "CONFIG_LOADER_CLASS = _SETTINGS.config_loader_class\n"
        "CONFIG_LOADER_ARGS = _SETTINGS.config_loader_args\n"
        "HOOKS = _SETTINGS.hooks\n"
        "DISABLE_HOOKS_FOR_PLUGINS = _SETTINGS.disable_hooks_for_plugins\n",
        encoding="utf-8",
    )
    for relative, content in CONFIG_FILES.items():
        path = root / "conf" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(root))
        yield CONFIG_PACKAGE
    # Paquet retiré des modules importés : aucun test ultérieur ne le voit
    for name in [name for name in sys.modules if name.split(".")[0] == CONFIG_PACKAGE]:
        del sys.modules[name]


# ──────────────────────────────────────────────────────────────────────
# Helm
# ──────────────────────────────────────────────────────────────────────


# Fonction de résolution de la commande helm
def helm_command() -> Optional[List[str]]:
    """Return the command running Helm (``HELM_BIN``, PATH, then WSL), ``None`` without Helm."""
    candidates = []
    if os.environ.get("HELM_BIN"):
        candidates.append(shlex.split(os.environ["HELM_BIN"], posix=os.name != "nt"))
    if shutil.which("helm"):
        candidates.append([shutil.which("helm")])
    if shutil.which("wsl"):
        candidates.append(["wsl", "-e", "helm"])
    for candidate in candidates:
        try:
            completed = subprocess.run([*candidate, "version", "--short"], capture_output=True, timeout=120, check=False)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if completed.returncode == 0:
            return candidate
    return None


# Fonction de résolution de la commande kubeconform
def kubeconform_command() -> Optional[List[str]]:
    """Return the command running kubeconform (``KUBECONFORM_BIN``, PATH, then WSL), ``None`` without it."""
    candidates = []
    if os.environ.get("KUBECONFORM_BIN"):
        candidates.append(shlex.split(os.environ["KUBECONFORM_BIN"], posix=os.name != "nt"))
    if shutil.which("kubeconform"):
        candidates.append([shutil.which("kubeconform")])
    if shutil.which("wsl"):
        candidates.append(["wsl", "-e", "kubeconform"])
    for candidate in candidates:
        try:
            completed = subprocess.run([*candidate, "-v"], capture_output=True, timeout=120, check=False)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if completed.returncode == 0:
            return candidate
    return None


# ──────────────────────────────────────────────────────────────────────
# Template copier
# ──────────────────────────────────────────────────────────────────────

# Racine du dépôt : `copier.yml` et `template/`
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
# Fichiers du template, copiés dans l'instantané lu par copier
TEMPLATE_PATHS = ("copier.yml", "template")
# Identité des commits des dépôts temporaires (aucune configuration git globale requise)
GIT_IDENTITY = ["-c", "user.name=armature-tests", "-c", "user.email=tests@example.org", "-c", "commit.gpgsign=false"]

# Jeux de réponses du smoke : stockage, cadences, téléchargements, lecteur du service et
# exposition à l'API variés
ANSWER_SETS: Dict[str, Dict[str, Any]] = {
    # Mensuel, séries simulées, aucun lecteur du service
    "monthly": {
        "project_name": "smoke-monthly",
        "entry_points": [{"name": "monthly", "cron": "0 6 5 * *"}],
    },
    # Trimestriel, téléchargements statflows, frontend lecteur du service
    "quarterly-downloads": {
        "project_name": "smoke-downloads",
        "downloads": True,
        "statflows_provider": "oecd",
        "serving_reader": True,
        "frontend_url": "https://dashboard.example.org",
        "entry_points": [{"name": "quarterly", "cron": "0 6 10 1,4,7,10 *"}],
    },
    # Mensuel et trimestriel, séries simulées, frontend lecteur du service
    "two-cadences": {
        "project_name": "smoke-cadences",
        "serving_reader": True,
        "entry_points": [
            {"name": "monthly", "cron": "0 6 5 * *"},
            {"name": "quarterly", "cron": "0 6 10 1,4,7,10 *"},
        ],
    },
    # Mensuel, séries simulées, catalogue de service exposé à l'API de lecture d'une plateforme
    "exposure": {
        "project_name": "smoke-exposure",
        "api_exposure": True,
        "entry_points": [{"name": "monthly", "cron": "0 6 5 * *"}],
    },
    # Mensuel, séries simulées, tables Parquet : ni DuckLake, ni PostgreSQL
    "files": {
        "project_name": "smoke-files",
        "storage": "none",
        "entry_points": [{"name": "monthly", "cron": "0 6 5 * *"}],
    },
}


# Fonction d'exécution d'une commande git
def git(cwd: Path, *args: str) -> str:
    """Run git in ``cwd`` and return its output, failing on a non-zero exit code."""
    completed = subprocess.run(
        ["git", *GIT_IDENTITY, *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=False,
    )
    assert completed.returncode == 0, f"git {' '.join(args)}: {completed.stdout}{completed.stderr}"
    return completed.stdout


# Fonction d'instantané du template
def snapshot_template(destination: Path) -> Path:
    """Copy the template of the working tree into a new git repository, committed.

    copier reads a git template at a commit: the snapshot makes the uncommitted
    changes of the working tree the tested template, and gives ``copier update``
    commits to move between.

    Args:
        destination: Empty or missing folder of the snapshot.

    Returns:
        The snapshot folder.
    """
    destination.mkdir(parents=True, exist_ok=True)
    for name in TEMPLATE_PATHS:
        source = REPOSITORY_ROOT / name
        if source.is_dir():
            shutil.copytree(source, destination / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        else:
            shutil.copy2(source, destination / name)
    git(destination, "init", "-q", "-b", "main")
    git(destination, "add", "-A")
    git(destination, "commit", "-q", "-m", "template")
    return destination


# Fonction de rendu d'un projet
def render_project(source: Path, destination: Path, answers: Dict[str, Any], **options: Any) -> Path:
    """Generate a project from the template snapshot ``source``, without prompts.

    Args:
        source: Template snapshot (see :func:`snapshot_template`).
        destination: Folder of the generated project.
        answers: Answers; the defaults of ``copier.yml`` complete them.
        **options: Further options of ``copier.run_copy``.

    Returns:
        The project folder.
    """
    from copier import run_copy

    run_copy(
        str(source), str(destination), data=answers, defaults=True, unsafe=True, vcs_ref="HEAD",
        quiet=True, **options,
    )
    return destination


@pytest.fixture(scope="session")
def template_source(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Snapshot of the template of the working tree, as a committed git repository."""
    pytest.importorskip("copier")
    return snapshot_template(tmp_path_factory.mktemp("template-source"))
