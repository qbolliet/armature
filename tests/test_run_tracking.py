"""Suivi dans le run actif (ouvert par un hook) et fermeture des runs orphelins.

Chaque test ouvre ses runs dans un magasin MLflow ``file:`` temporaire (fixture
``mlflow_uri``) ; aucun ne doit lever pour une raison de suivi.
"""

from __future__ import annotations

import logging
from datetime import timedelta

import pandas as pd
import pytest

mlflow = pytest.importorskip("mlflow")

from armature.tracking import NULL_TRACKER, ActiveRunTracker  # noqa: E402
from armature.tracking.publish import (  # noqa: E402
    DESCRIPTION_TAG,
    active_run_id,
    build_tracker,
    close_stale_runs,
)


@pytest.fixture
def client(mlflow_uri: str):
    """Client du magasin temporaire, désigné comme magasin courant de MLflow."""
    mlflow.set_tracking_uri(mlflow_uri)
    mlflow.set_experiment("project-test")
    yield mlflow.tracking.MlflowClient(mlflow_uri)
    while mlflow.active_run():
        mlflow.end_run()


# ── Tracker du run actif ───────────────────────────────────────────────────


def test_active_run_tracker_is_a_no_op_without_active_run(client) -> None:
    tracker = ActiveRunTracker()
    tracker.log_metrics({"a": 1.0})
    tracker.set_tags({"health": "ok"})
    tracker.log_table(pd.DataFrame({"a": [1]}), "t/x.csv")
    assert active_run_id() is None
    assert build_tracker() is NULL_TRACKER


def test_active_run_tracker_writes_into_the_active_run(client) -> None:
    with mlflow.start_run() as run:
        tracker = build_tracker()
        assert isinstance(tracker, ActiveRunTracker)
        tracker.log_metrics({"output/rows": 3.0, "nan": float("nan")}, step=2020)
        tracker.set_tags({"health": "ok"})
        tracker.log_params({"edition": "E2017"})
        tracker.log_text("# rapport", "report/summary.md")
        tracker.log_dict({"a": 1}, "model/coefficients.json")
        tracker.log_table(pd.DataFrame({"a": [1]}), "tables/x.csv")
        build_tracker(log_tables=False).log_table(pd.DataFrame({"a": [1]}), "tables/y.csv")
    data = client.get_run(run.info.run_id).data
    assert data.metrics == {"output/rows": 3.0}
    assert [m.step for m in client.get_metric_history(run.info.run_id, "output/rows")] == [2020]
    assert data.tags["health"] == "ok" and data.params["edition"] == "E2017"
    files = {a.path for folder in ("report", "model", "tables") for a in client.list_artifacts(run.info.run_id, folder)}
    assert files == {"report/summary.md", "model/coefficients.json", "tables/x.csv"}


def test_a_rejected_write_is_only_a_warning(client, caplog) -> None:
    with mlflow.start_run():
        tracker = ActiveRunTracker()
        tracker.log_params({"p": "1"})
        with caplog.at_level(logging.WARNING):
            # MLflow refuse de changer la valeur d'un paramètre déjà journalisé
            tracker.log_params({"p": "2"})
    assert "log_params failed" in caplog.text



# ── Runs orphelins ─────────────────────────────────────────────────────────


def test_close_stale_runs_closes_the_running_runs_of_the_workflow_only(client) -> None:
    experiment = client.get_experiment_by_name("project-test").experiment_id
    stale = client.create_run(experiment, tags={"workflow_id": "wf-1", "node": "estimate_e2017"})
    other = client.create_run(experiment, tags={"workflow_id": "wf-2", "node": "publish_serving"})
    own = client.create_run(experiment, tags={"workflow_id": "wf-1", "node": "maintain_ducklake"})

    closed = close_stale_runs(
        "wf-1", ["project-test", "absent"], timedelta(0), exclude_run_id=own.info.run_id, client=client
    )

    assert closed == 1
    run = client.get_run(stale.info.run_id)
    assert run.info.status == "FAILED" and run.data.tags["health"] == "failed"
    assert run.data.tags[DESCRIPTION_TAG] == "### ❌ estimate_e2017 — échec\ntâche interrompue — voir Argo"
    assert client.get_run(other.info.run_id).info.status == "RUNNING"
    assert client.get_run(own.info.run_id).info.status == "RUNNING"


def test_close_stale_runs_respects_the_minimum_age_and_never_raises(client) -> None:
    experiment = client.get_experiment_by_name("project-test").experiment_id
    client.create_run(experiment, tags={"workflow_id": "wf-1"})
    assert close_stale_runs("wf-1", ["project-test"], timedelta(hours=1), client=client) == 0
    assert close_stale_runs("wf-1", ["project-test"], client=object()) == 0
