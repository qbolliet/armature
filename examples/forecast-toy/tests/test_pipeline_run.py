"""End-to-end run of the project in the ``test`` environment, twice.

The first run computes every series and fills the serving catalog; the second
one finds nothing stale and recomputes nothing. Each node publishes a run
report whose checks all target an emitted metric.
"""
# Importation des modules
from dataclasses import replace
from pathlib import Path

import pytest

from conftest import run_command, succeeded

# Chaque exécution démarre un interpréteur, Kedro et MLflow
pytestmark = pytest.mark.slow

PACKAGE = "forecast_toy"


# Lecture d'une table du catalogue de service
def serving_rows(test_root: Path, table: str) -> int:
    """Return the number of rows of a published table."""
    from armature.kedro.config import load_parameters
    from armature.kedro.datasets import DuckLakeCatalogsDataset

    from forecast_toy.locations import location

    catalogs = DuckLakeCatalogsDataset(credentials={"file_root": str(test_root / "ducklake")}).load()
    # Emplacement du catalogue de service lu dans les paramètres de l'environnement `test`
    serving = location(load_parameters(env="test")["serving"])
    handle = catalogs.table(replace(serving, table=table))
    return int(handle.query(f"SELECT count(*) AS n FROM {handle.qualified_name}")["n"].iloc[0])


def test_two_runs_compute_then_skip(test_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mlflow = pytest.importorskip("mlflow")
    from armature.kedro.config import load_parameters

    succeeded(run_command(test_root, "-m", PACKAGE, "--env", "test", WORKFLOW_ID="first"))
    assert serving_rows(test_root, "forecasts") > 0
    assert serving_rows(test_root, "observations") > 0

    succeeded(run_command(test_root, "-m", PACKAGE, "--env", "test", WORKFLOW_ID="second"))

    # Exécution locale : un run MLflow par exécution du pipeline (un par nœud dans les pods)
    monkeypatch.setenv("MLFLOW_ALLOW_FILE_STORE", "true")
    client = mlflow.tracking.MlflowClient((test_root / "mlruns").as_uri())
    runs = sorted(
        (run for experiment in client.search_experiments() for run in client.search_runs([experiment.experiment_id])),
        key=lambda run: run.info.start_time,
    )
    assert len(runs) == 2
    first, second = (run.data.metrics for run in runs)
    assert first["forecasts/units/n_written"] > 0 and first["freshness/units_planned"] > 0
    # Second run : aucune série périmée, rien recalculé, publication inchangée
    assert second["freshness/units_planned"] == 0.0 and second["forecasts/units/n_written"] == 0.0
    assert second["serving/forecasts/rows"] == first["serving/forecasts/rows"]
    # Jeu au contrat de données, publié et audité dans la même transaction
    dataset = "serving/datasets/forecasts_by_series/rows"
    assert first[dataset] > 0 and second[dataset] == first[dataset]
    # Rapports de run : santé publiée, aucun contrôle en erreur
    assert all(run.data.tags.get("health") in {"ok", "warning"} for run in runs), [run.data.tags for run in runs]
    # Chaque contrôle déclaré vise une métrique émise au premier run (tout est calculé)
    checks = load_parameters(env="test")["tracking"]["CHECKS"]
    missing = [check["metric"] for node in checks.values() for check in node if check["metric"] not in first]
    assert not missing, missing
