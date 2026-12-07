"""Rapport de run d'un nœud Kedro : ordre de publication, configuration du suivi.

La construction générique du rapport d'un nœud est couverte par
``tests/test_node_report.py``.

Tests sans MLflow : les trackers sont des ``CapturingTracker``.
"""

from __future__ import annotations

import pytest

from armature.kedro.config import load_config_section
from armature.kedro.nodes import NodeReporting, finish_step
from armature.steps.result import StepResult
from armature.tracking import CapturingTracker
from armature.tracking.sections import SectionsRegistry

TRACKING = {
    "CHECKS": {
        "score_regions": [
            {"metric": "scores/cells/n_total", "op": ">", "threshold": 0, "label": "Cellules"}
        ]
    },
    "REPORT": {"HTML": False},
}
# Registre vide : ces tests portent sur les contrôles et la publication, pas sur les sections
NO_SECTIONS = SectionsRegistry()


# ── Rapport d'un nœud ──────────────────────────────────────────────────────


def test_the_report_is_published_after_the_registries_and_before_the_failure() -> None:
    journal = []

    class _Registry:
        def save(self) -> None:
            journal.append("registry")

    class _Tracker(CapturingTracker):
        def set_tags(self, tags):
            journal.append("report")
            super().set_tags(tags)

    tracker = _Tracker()
    reporting = NodeReporting(
        "publish_serving", TRACKING, sections=NO_SECTIONS, step_tracker=tracker, report_tracker=tracker
    )
    with pytest.raises(RuntimeError) as raised:
        finish_step(StepResult("serving", 1, 0, failures={"publication": "boom"}), _Registry(), reporting=reporting)
    assert journal[0] == "registry" and "report" in journal
    assert raised.value.report_published is True
    assert tracker.tags["health"] == "failed"
    assert tracker.tags["mlflow.note.content"].startswith("### ❌ publish_serving — échec")


# ── Configuration du suivi ─────────────────────────────────────────────────


def test_mlflow_configuration_reads_only_tracking_variables(
    config_project: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Expérience, nom du run et serveur lus dans l'environnement par le résolveur du projet."""
    monkeypatch.setenv("MLFLOW_EXPERIMENT_NAME", "configtoy-02-fit")
    monkeypatch.setenv("WORKFLOW_ID", "wf-1")
    monkeypatch.delenv("MLFLOW_TRACKING_URI", raising=False)
    mlflow_config = load_config_section("mlflow", "base", config_project)
    assert mlflow_config["server"]["mlflow_tracking_uri"] is None
    assert mlflow_config["tracking"]["experiment"]["name"] == "configtoy-02-fit"
    assert mlflow_config["tracking"]["run"]["name"] == "wf-1"
