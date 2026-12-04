"""Suivi dans le run actif ouvert par kedro-mlflow : datasets de suivi des nœuds, hook gardé.

Le tracker du run actif et la fermeture des runs orphelins sont couverts par les
tests du socle (``tests/armature/test_run_tracking.py``).

Chaque test ouvre ses runs dans un magasin MLflow ``file:`` temporaire (fixture
``mlflow_uri``) ; aucun ne doit lever pour une raison de suivi.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

mlflow = pytest.importorskip("mlflow")

from kedro.io import DatasetError  # noqa: E402

from armature.kedro.mlflow_datasets import MlflowRunMetricsDataset, MlflowTablesDataset  # noqa: E402
from armature.tracking import ActiveRunTracker  # noqa: E402

# Expérience du magasin temporaire
EXPERIMENT = "toy-test"


# Pas MLflow d'une unité déclaré par le projet fictif : l'année d'une édition (`E2017`)
def edition_step(label: str):
    return int(label[1:]) if label[:1] == "E" and label[1:].isdigit() else None


# Chemin d'import de la fonction, tel que le catalogue le déclare (`unit_step:`)
EDITION_STEP = f"{__name__}.edition_step"


@pytest.fixture
def client(mlflow_uri: str):
    """Client du magasin temporaire, désigné comme magasin courant de MLflow."""
    mlflow.set_tracking_uri(mlflow_uri)
    mlflow.set_experiment(EXPERIMENT)
    yield mlflow.tracking.MlflowClient(mlflow_uri)
    while mlflow.active_run():
        mlflow.end_run()


# ── Datasets de suivi des nœuds ────────────────────────────────────────────


def test_metrics_dataset_writes_only_what_the_run_lacks(client) -> None:
    with mlflow.start_run() as run:
        ActiveRunTracker().log_metrics({"model/r_squared": 0.7})
        ActiveRunTracker().log_metrics({"model/cells/n_total": 5.0}, step=2017)
        MlflowRunMetricsDataset(prefix="", unit_step=EDITION_STEP).save(
            {
                "model/r_squared": 0.7,
                "units/planned": 2.0,
                "E2017/model/cells/n_total": 5.0,
                "E2022/model/cells/n_total": 7.0,
                "E2022/model/cells/n_dropped": 3.0,
            }
        )
    run_id = run.info.run_id
    assert len(client.get_metric_history(run_id, "model/r_squared")) == 1
    assert client.get_run(run_id).data.metrics["units/planned"] == 2.0
    # Métrique d'unité déjà présente sous son nom : aucune écriture supplémentaire
    history = client.get_metric_history(run_id, "model/cells/n_total")
    assert [(m.step, m.value) for m in history] == [(2017, 5.0)]
    # Métrique d'unité absente du run : écrite sous son nom, au pas de son unité
    dropped = client.get_metric_history(run_id, "model/cells/n_dropped")
    assert [(m.step, m.value) for m in dropped] == [(2022, 3.0)]


def test_without_unit_step_every_key_is_a_metric_of_the_node(client) -> None:
    with mlflow.start_run() as run:
        MlflowRunMetricsDataset(prefix="").save({"E2017/model/cells/n_total": 5.0})
    assert client.get_run(run.info.run_id).data.metrics == {"E2017/model/cells/n_total": 5.0}


def test_an_unknown_unit_step_is_refused() -> None:
    with pytest.raises(DatasetError, match="unit_step"):
        MlflowRunMetricsDataset(prefix="", unit_step="no_such_module.edition_step")


def test_metrics_dataset_is_inert_without_run_and_keeps_names_unprefixed(client) -> None:
    MlflowRunMetricsDataset(prefix="").save({"units/planned": 1.0})
    assert client.search_runs([client.get_experiment_by_name(EXPERIMENT).experiment_id]) == []


def test_tables_dataset_writes_csv_artifacts_at_their_paths(client) -> None:
    with mlflow.start_run() as run:
        MlflowTablesDataset().save(
            {"download/queries": pd.DataFrame({"a": [1]}), "E2017/output/rows_by_year": pd.DataFrame({"y": [1]}),
             "not_a_table": 3}
        )
    paths = {a.path for a in client.list_artifacts(run.info.run_id, "download")}
    paths |= {a.path for a in client.list_artifacts(run.info.run_id, "E2017/output")}
    assert paths == {"download/queries.csv", "E2017/output/rows_by_year.csv"}


# ── Hook kedro-mlflow gardé ────────────────────────────────────────────────


def test_guarded_hook_disables_tracking_on_an_unreachable_server(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    from armature.kedro.mlflow_hook import GuardedMlflowHook, probe_tracking_uri

    assert probe_tracking_uri("http://127.0.0.1:9") is not None
    hook = GuardedMlflowHook()
    context = SimpleNamespace(
        config_loader={"mlflow": {"server": {"mlflow_tracking_uri": "http://127.0.0.1:9"}}},
        project_path=tmp_path,
    )
    # Avertissements relevés sur le logger du module (la configuration de journalisation de
    # Kedro peut ne pas propager jusqu'à la racine)
    warnings: list = []
    monkeypatch.setattr("armature.kedro.mlflow_hook.logger.warning", lambda message, *a: warnings.append(message))
    hook.after_context_created(context)
    assert not hook.tracking_enabled and any("injoignable" in message for message in warnings)
    # Hooks suivants inertes : aucune exception, aucun run ouvert
    hook.before_node_run(SimpleNamespace(name="n"), None, {"params:x": 1}, False)
    hook.after_pipeline_run({}, None, None)
    assert mlflow.active_run() is None


def test_guarded_hook_without_uri_disables_tracking(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from armature.kedro.mlflow_hook import GuardedMlflowHook

    hook = GuardedMlflowHook()
    hook.after_context_created(SimpleNamespace(config_loader={"mlflow": {}}, project_path=tmp_path))
    assert not hook.tracking_enabled
