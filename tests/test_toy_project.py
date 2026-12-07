"""Projet Kedro jouet construit sur armature, de bout en bout, sans aucun code du dépôt.

Le projet ``toy_project`` (espace de noms ``toy``) est écrit dans un dossier temporaire :
réglages par ``project_settings``, commandes par ``make_cli``, deux nœuds (préparation puis
calcul d'un score écrit dans une table DuckLake), catalogues DuckLake fichiers et magasin
MLflow ``file:`` sous la racine de test (``TOY_TEST_ROOT``). Il est exercé comme un projet
réel, en sous-processus : ``kedro toy render-argo``, ``kedro toy config-check`` et
``python -m toy_project``. Le projet n'importe que le socle, Kedro et ses greffons.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path
from typing import Dict

import kedro
import pytest
import yaml

# Chaque commande démarre un interpréteur et charge Kedro et ses greffons
pytestmark = pytest.mark.slow

NAMESPACE = "toy"
PACKAGE = "toy_project"
CHART = "toy-chart"
EXPERIMENT = "toy-test"
TIMEOUT_SECONDS = 600

PYPROJECT = f"""\
[project]
name = "{PACKAGE}"
version = "0.1.0"

[tool.kedro]
package_name = "{PACKAGE}"
project_name = "{PACKAGE}"
kedro_init_version = "{kedro.__version__}"
source_dir = "src"
"""

PACKAGE_FILES = {
    "__init__.py": '"""Projet jouet."""\n',
    "__main__.py": '''\
"""Point d'entrée ``python -m toy_project``."""
import sys
from pathlib import Path

from kedro.framework.cli.utils import find_run_command
from kedro.framework.project import configure_project


def main(*args, **kwargs):
    package_name = Path(__file__).parent.name
    configure_project(package_name)
    kwargs["standalone_mode"] = not hasattr(sys, "ps1")
    return find_run_command(package_name)(*args, **kwargs)


if __name__ == "__main__":
    main()
''',
    "settings.py": '''\
"""Réglages Kedro du projet jouet."""
from armature.kedro.settings import project_settings

_SETTINGS = project_settings("toy", test_root_env="TOY_TEST_ROOT")
CONF_SOURCE = _SETTINGS.conf_source
CONFIG_LOADER_CLASS = _SETTINGS.config_loader_class
CONFIG_LOADER_ARGS = _SETTINGS.config_loader_args
HOOKS = _SETTINGS.hooks
DISABLE_HOOKS_FOR_PLUGINS = _SETTINGS.disable_hooks_for_plugins
''',
    "cli.py": '''\
"""Commandes du projet jouet : ``kedro toy …``."""
from armature.ducklake import DuckLakeLocation
from armature.kedro.cli import make_cli, run  # noqa: F401


def expected_datasets(parameters):
    return {"model.scores": DuckLakeLocation(**parameters["model"]["LOCATION"])}


cli = make_cli("toy", expected_datasets=expected_datasets)
''',
    "nodes.py": '''\
"""Nœuds du projet jouet."""
import pandas as pd

from armature.ducklake import DuckLakeLocation
from armature.kedro.nodes import finish_step
from armature.steps.result import StepResult


def prepare_features(model):
    regions = list(model["REGIONS"])
    return pd.DataFrame({"region": regions, "value": [float(i + 1) for i in range(len(regions))]})


def score_regions(features, catalogs, model):
    handle = catalogs.table(DuckLakeLocation(**model["LOCATION"]))
    scores = features.assign(score=features["value"] / features["value"].sum())
    handle.upsert(scores, ["region"])
    result = StepResult("score_regions", len(scores), len(scores), metrics={"output/rows": len(scores)})
    return finish_step(result, outputs={"table": handle}, artifacts=False)
''',
    "pipeline_registry.py": '''\
"""Pipelines du projet jouet."""
from argo_kedro.pipeline import Node
from kedro.pipeline import Pipeline

from toy_project.nodes import prepare_features, score_regions

TAGS = ["experiment.toy-01-model", "cadence.hourly"]


def register_pipelines(parameters=None):
    pipeline = Pipeline([
        Node(prepare_features, "params:model", "model.features", name="prepare_features", tags=TAGS),
        Node(
            score_regions, ["model.features", "ducklake.catalogs", "params:model"],
            {"table": "model.scores", "metrics": "mlflow.metrics.score_regions"},
            name="score_regions", tags=TAGS,
        ),
    ])
    return {"__default__": pipeline}
''',
}

LOCATION = {
    "dbname": "models", "catalog_alias": "models", "schema": "scores",
    "bucket": "toy-bucket", "data_path": "toy/datasets/models/",
}
TEST_LOCATION = {**LOCATION, "bucket": None}

MLFLOW = """\
server:
  mlflow_tracking_uri: ${{toy.env:MLFLOW_TRACKING_URI,{default}}}
tracking:
  disable_tracking:
    pipelines: []
  experiment:
    name: ${{toy.env:MLFLOW_EXPERIMENT_NAME,{experiment}}}
    restore_if_deleted: true
  run:
    id: null
    name: ${{toy.env:WORKFLOW_ID,local}}
    nested: true
"""


def _catalog(location: Dict[str, object]) -> Dict[str, object]:
    return {
        "ducklake.catalogs": {"type": "armature.kedro.datasets.DuckLakeCatalogsDataset", "credentials": "ducklake"},
        "model.scores": {
            "type": "armature.kedro.datasets.DuckLakeTableDataset", "credentials": "ducklake", "location": location,
        },
        "mlflow.metrics.{node}": {"type": "armature.kedro.mlflow_datasets.MlflowRunMetricsDataset", "prefix": ""},
    }


CONFIGURATION: Dict[str, object] = {
    "base/parameters_model.yml": {"model": {"REGIONS": ["north", "south"], "LOCATION": LOCATION}},
    "base/catalog.yml": _catalog(LOCATION),
    "base/credentials.yml": {"ducklake": {
        "postgres": {"host": "", "port": "5432", "user": "", "password": ""},
        "s3": {"endpoint": "", "access_key_id": "", "secret_access_key": ""},
    }},
    "base/mlflow.yml": MLFLOW.format(default="null", experiment="toy-local"),
    "base/argo.yml": {
        "namespace": "toy",
        "deployment": {
            "image": "registry.example/toy", "tag": "latest", "target_platform": "linux/amd64",
            "context": "./", "dockerfile": "Dockerfile",
        },
        "runner": {"use_memory_datasets": True},
        "machine_types": {"small": {"mem": 2, "cpu": 1, "num_gpu": 0, "emph_storage": 5}},
        "default_machine_type": "small",
        "workflow": {
            "chart": CHART,
            "chart_environments": ["prod"],
            "entry_points": {"hourly": {"tag": "cadence.hourly", "schedule": "15 * * * *"}},
        },
    },
    # Environnement rendu pour le chart : une région de plus
    "prod/parameters_model.yml": {"model": {"REGIONS": ["north", "south", "east"]}},
    # Environnement de test : tout sous la racine temporaire, catalogues fichiers
    "test/parameters_model.yml": {"model": {"LOCATION": TEST_LOCATION}},
    "test/catalog.yml": _catalog(TEST_LOCATION),
    "test/credentials.yml": {"ducklake": {"file_root": "${toy.test_root:ducklake}"}},
    "test/mlflow.yml": MLFLOW.format(default="${toy.test_root:mlruns}", experiment=EXPERIMENT),
    # Environnement divergent : le paramètre désigne un autre schéma que le catalogue
    "drift/parameters_model.yml": {"model": {"LOCATION": {"schema": "scores_v2"}}},
}


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Projet jouet écrit dans un dossier temporaire."""
    root = tmp_path_factory.mktemp("toy_project")
    (root / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    package = root / "src" / PACKAGE
    package.mkdir(parents=True)
    for name, text in PACKAGE_FILES.items():
        (package / name).write_text(text, encoding="utf-8")
    # Environnement d'exécution par défaut : dossier exigé par Kedro, même vide
    (root / "conf" / "local").mkdir(parents=True)
    for name, content in CONFIGURATION.items():
        path = root / "conf" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        text = content if isinstance(content, str) else yaml.safe_dump(content, sort_keys=False)
        path.write_text(text, encoding="utf-8")
    return root


def _run(project: Path, *args: str, **environ: str) -> subprocess.CompletedProcess:
    """Exécute une commande Python dans le dossier du projet, paquet du projet importable."""
    variables = {key: value for key, value in os.environ.items() if not key.startswith(("MLFLOW_", "KEDRO_ENV"))}
    paths = [str(project / "src"), *filter(None, [variables.get("PYTHONPATH")])]
    variables.update({
        "PYTHONPATH": os.pathsep.join(paths), "KEDRO_DISABLE_TELEMETRY": "true",
        "MLFLOW_DISABLE_AGENT_HINT": "1", "PYTHONIOENCODING": "utf-8", **environ,
    })
    return subprocess.run(
        [sys.executable, *args], cwd=project, env=variables, capture_output=True, text=True,
        encoding="utf-8", timeout=TIMEOUT_SECONDS,
    )


def _ok(result: subprocess.CompletedProcess) -> str:
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_the_project_code_imports_only_the_skeleton() -> None:
    """Modules importés par le projet : le socle, Kedro, argo-kedro, pandas et la bibliothèque standard."""
    imported = set()
    for text in PACKAGE_FILES.values():
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module.split(".")[0])
    assert imported == {"armature", "argo_kedro", "kedro", "pandas", "pathlib", "sys", PACKAGE}


def test_render_argo_writes_then_checks_the_dag_data(project: Path) -> None:
    output = _ok(_run(project, "-m", "kedro", NAMESPACE, "render-argo"))
    path = project / "helm" / CHART / "files" / "dag-prod.yaml"
    assert f"Written {path}" in output
    text = path.read_text(encoding="utf-8")
    # En-tête : commande, configuration lue et chart du projet
    assert f"kedro {NAMESPACE} render-argo" in text and "conf/base/argo.yml" in text and CHART in text
    data = yaml.safe_load(text)
    assert [(entry["name"], entry["cron"]) for entry in data["entryPoints"]] == [("hourly", "15 * * * *")]
    assert "up to date" in _ok(_run(project, "-m", "kedro", NAMESPACE, "render-argo", "--check"))
    # Fichier modifié à la main : le contrôle échoue avec le diff
    path.write_text(text.replace("15 * * * *", "30 * * * *"), encoding="utf-8")
    stale = _run(project, "-m", "kedro", NAMESPACE, "render-argo", "--check")
    assert stale.returncode == 1 and "out of date" in stale.stdout + stale.stderr


def test_config_check_compares_the_catalog_to_the_parameters(project: Path, tmp_path: Path) -> None:
    output = _ok(_run(project, "-m", "kedro", NAMESPACE, "config-check", "-e", "test", TOY_TEST_ROOT=str(tmp_path)))
    assert "Environment 'test': 1 datasets consistent with the parameters." in output
    drift = _run(project, "-m", "kedro", NAMESPACE, "config-check", "-e", "drift")
    assert drift.returncode == 1
    assert "model.scores:" in drift.stderr and "scores_v2" in drift.stderr


def test_python_m_runs_the_pipeline_with_tracking(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("dt_ducklake_manager")
    mlflow = pytest.importorskip("mlflow")
    uri = (tmp_path / "mlruns").as_uri()
    _ok(_run(
        project, "-m", PACKAGE, "--env", "test", TOY_TEST_ROOT=str(tmp_path),
        MLFLOW_TRACKING_URI=uri, MLFLOW_ALLOW_FILE_STORE="true", WORKFLOW_ID="wf-toy",
    ))
    # Table DuckLake écrite dans le catalogue fichier sous la racine de test
    from armature.ducklake import DuckLakeLocation
    from armature.kedro.datasets import DuckLakeCatalogsDataset

    catalogs = DuckLakeCatalogsDataset(credentials={"file_root": str(tmp_path / "ducklake")}).load()
    table = catalogs.table(DuckLakeLocation(**TEST_LOCATION))
    scores = table.query(f"SELECT region, score FROM {table.qualified_name} ORDER BY region")
    assert list(scores["region"]) == ["north", "south"] and scores["score"].sum() == pytest.approx(1.0)
    # Run MLflow du pipeline, étiqueté par les hooks du socle, métriques du nœud (magasin
    # fichier lu par MLflow 3 sur autorisation explicite)
    monkeypatch.setenv("MLFLOW_ALLOW_FILE_STORE", "true")
    client = mlflow.tracking.MlflowClient(uri)
    experiment = client.get_experiment_by_name(EXPERIMENT)
    (run,) = client.search_runs([experiment.experiment_id])
    assert run.info.status == "FINISHED"
    assert run.data.tags["kedro_env"] == "test" and run.data.tags["forced"] == "none"
    assert run.data.metrics["output/rows"] == 2.0 and run.data.metrics["units/planned"] == 2.0
