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

from kedro_pipeline.io.mlflow_datasets import MlflowRunMetricsDataset, MlflowTablesDataset  # noqa: E402
from armature.tracking import ActiveRunTracker  # noqa: E402


@pytest.fixture
def client(mlflow_uri: str):
    """Client du magasin temporaire, désigné comme magasin courant de MLflow."""
    mlflow.set_tracking_uri(mlflow_uri)
    mlflow.set_experiment("trade-test")
    yield mlflow.tracking.MlflowClient(mlflow_uri)
    while mlflow.active_run():
        mlflow.end_run()


# ── Datasets de suivi des nœuds ────────────────────────────────────────────


def test_metrics_dataset_writes_only_what_the_run_lacks(client) -> None:
    with mlflow.start_run() as run:
        ActiveRunTracker().log_metrics({"gravity/r_squared": 0.7})
        ActiveRunTracker().log_metrics({"network/import/cells/n_total": 5.0}, step=2017)
        MlflowRunMetricsDataset(prefix="").save(
            {
                "gravity/r_squared": 0.7,
                "units/planned": 2.0,
                "HS2017/network/import/cells/n_total": 5.0,
                "HS2022/network/import/cells/n_total": 7.0,
            }
        )
    run_id = run.info.run_id
    assert len(client.get_metric_history(run_id, "gravity/r_squared")) == 1
    assert client.get_run(run_id).data.metrics["units/planned"] == 2.0
    # Métrique d'unité déjà présente sous son nom : aucune écriture supplémentaire
    history = client.get_metric_history(run_id, "network/import/cells/n_total")
    assert [(m.step, m.value) for m in history] == [(2017, 5.0)]


def test_metrics_dataset_is_inert_without_run_and_keeps_names_unprefixed(client) -> None:
    MlflowRunMetricsDataset(prefix="").save({"units/planned": 1.0})
    assert client.search_runs([client.get_experiment_by_name("trade-test").experiment_id]) == []


def test_tables_dataset_writes_csv_artifacts_at_their_paths(client) -> None:
    with mlflow.start_run() as run:
        MlflowTablesDataset().save(
            {"download/queries": pd.DataFrame({"a": [1]}), "HS2017/output/rows_by_year": pd.DataFrame({"y": [1]}),
             "not_a_table": 3}
        )
    paths = {a.path for a in client.list_artifacts(run.info.run_id, "download")}
    paths |= {a.path for a in client.list_artifacts(run.info.run_id, "HS2017/output")}
    assert paths == {"download/queries.csv", "HS2017/output/rows_by_year.csv"}


# ── Hook kedro-mlflow gardé ────────────────────────────────────────────────


def test_guarded_hook_disables_tracking_on_an_unreachable_server(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    from kedro_pipeline.mlflow_hook import GuardedMlflowHook, probe_tracking_uri

    assert probe_tracking_uri("http://127.0.0.1:9") is not None
    hook = GuardedMlflowHook()
    context = SimpleNamespace(
        config_loader={"mlflow": {"server": {"mlflow_tracking_uri": "http://127.0.0.1:9"}}},
        project_path=tmp_path,
    )
    # Avertissements relevés sur le logger du module (la configuration de journalisation de
    # Kedro peut ne pas propager jusqu'à la racine)
    warnings: list = []
    monkeypatch.setattr("kedro_pipeline.mlflow_hook.logger.warning", lambda message, *a: warnings.append(message))
    hook.after_context_created(context)
    assert not hook.tracking_enabled and any("injoignable" in message for message in warnings)
    # Hooks suivants inertes : aucune exception, aucun run ouvert
    hook.before_node_run(SimpleNamespace(name="n"), None, {"params:x": 1}, False)
    hook.after_pipeline_run({}, None, None)
    assert mlflow.active_run() is None


def test_guarded_hook_without_uri_disables_tracking(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from kedro_pipeline.mlflow_hook import GuardedMlflowHook

    hook = GuardedMlflowHook()
    hook.after_context_created(SimpleNamespace(config_loader={"mlflow": {}}, project_path=tmp_path))
    assert not hook.tracking_enabled
