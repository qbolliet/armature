"""Nœud de maintenance de fin de workflow : résultat vide, runs orphelins, déclarations du projet."""

from __future__ import annotations

import pytest

from armature.kedro.pipelines import maintenance
from armature.tracking.sections import SectionsRegistry

# Tests propres à l'extra `ducklake`
pytestmark = pytest.mark.ducklake


def test_maintenance_node_reports_an_empty_result() -> None:
    # Aucun catalogue configuré, hors workflow (aucun identifiant dans le contexte) :
    # aucun run orphelin recherché
    outputs = maintenance.maintain_ducklake(None, {"CATALOGS": [], "WEEKLY_DAY": 6}, {}, sections=SectionsRegistry())
    assert outputs == {
        "metrics": {
            "units/planned": 0.0, "units/succeeded": 0.0, "units/failed": 0.0,
            "ducklake/max_files_per_table": 0.0, "ducklake/tables_maintained": 0.0,
            "ducklake/snapshots_expired": 0.0, "ducklake/files_cleaned": 0.0,
            "ducklake/backups_failed": 0.0, "ducklake/backups_done": 0.0,
            "mlflow/stale_runs_closed": 0.0,
        }
    }


def test_maintenance_node_skips_the_stale_runs_when_disabled(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(maintenance, "close_stale_runs", lambda *args, **kwargs: calls.append(args) or 3)
    tracking = {"CONTEXT": {"workflow_id": "wf-1"}, "STALE_RUNS": {"EXPERIMENTS": ["e"]}}
    sections = SectionsRegistry()
    off = maintenance.maintain_ducklake(
        None, {"CATALOGS": [], "STALE_RUNS": {"ENABLED": False}}, tracking, sections=sections
    )
    assert off["metrics"]["mlflow/stale_runs_closed"] == 0.0 and not calls
    on = maintenance.maintain_ducklake(
        None, {"CATALOGS": [], "STALE_RUNS": {"ENABLED": True, "MIN_AGE_MINUTES": 10}}, tracking, sections=sections
    )
    assert on["metrics"]["mlflow/stale_runs_closed"] == 3.0
    # Âge minimal de la maintenance (10 minutes), non celui du suivi
    assert calls[0][0] == "wf-1" and calls[0][2].total_seconds() == 600


def test_maintenance_pipeline_binds_the_project_declarations() -> None:
    sections = SectionsRegistry()
    pipeline = maintenance.create_pipeline(
        sections=sections, tags=("experiment.ops", "mutex.ops"), machine_type="small"
    )
    (node,) = pipeline.nodes
    assert node.name == "maintain_ducklake" and node.machine_type == "small"
    assert set(node.tags) == {"experiment.ops", "mutex.ops", "onexit"}
    assert set(node.inputs) == {"ducklake.catalogs", "state.cursors", "params:maintenance", "params:tracking"}
    assert node.outputs == ["mlflow.metrics.maintain_ducklake"]
    # Registre des sections lié à la fonction du nœud : Kedro ne lui passe que ses entrées
    assert node.func.keywords == {"sections": sections}
