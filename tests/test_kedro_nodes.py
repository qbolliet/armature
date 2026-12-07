"""Mécanique commune des nœuds Kedro : sorties de suivi, ordre des échecs, hooks, datasets, maintenance."""

from __future__ import annotations

import pickle
from types import SimpleNamespace
from typing import Any, Dict, List

import pandas as pd
import pytest
from kedro.io import DatasetError
from statflows import ClientFactory

from armature.ducklake import (
    CheckedConnectorFactory,
    DuckLakeLocation,
    FileConnectorFactory,
    connector_factory_for,
)
from armature.freshness import ScopeFilter
from armature.kedro.datasets import ClientFactoryDataset, DuckLakeCatalogsDataset
from armature.kedro.hooks import RunHooks, with_resolved_n_jobs
from armature.kedro.nodes import (
    artifacts_of,
    finish_step,
    force_spec,
    metrics_of,
    n_jobs_of,
    reporting_outputs,
    reporting_values,
)
from armature.kedro.pipelines import maintenance
from armature.steps.result import StepResult
from armature.tracking.sections import SectionsRegistry

LOCATION = DuckLakeLocation(
    dbname="models", catalog_alias="models", schema="indicators",
    bucket="b", data_path="example/datasets/models/",
)


class _Registry:
    """Registre factice : consigne ses sauvegardes dans un journal partagé."""

    def __init__(self, journal: List[str]) -> None:
        self.journal = journal

    def save(self) -> None:
        self.journal.append("save")


# ── Sorties de suivi ──────────────────────────────────────────────────────


def test_metrics_carry_unit_counts_and_prefixed_unit_runs() -> None:
    child = StepResult("fit", 3, 3, metrics={"freshness/units_new_data": 3})
    result = StepResult("fit", 2, 1, failures={"E2017": "boom"}, children={"E2022": child})
    metrics = metrics_of(result)
    assert metrics["units/planned"] == 2 and metrics["units/failed"] == 1
    assert metrics["E2022/freshness/units_new_data"] == 3.0


def test_artifacts_are_partitioned_without_extension() -> None:
    table = pd.DataFrame({"a": [1]})
    child = StepResult("fit", artifacts={"output/rows_by_year.csv": table})
    result = StepResult("fit", artifacts={"download/queries.csv": table, "x": "not a table"},
                        children={"E2017": child})
    assert set(artifacts_of(result)) == {"download/queries", "E2017/output/rows_by_year"}


def test_reporting_values_target_the_declared_outputs_only() -> None:
    outputs = reporting_outputs("score_models")
    values = reporting_values([outputs["metrics"], "models.scores"], StepResult("score", 1, 1))
    assert list(values) == ["mlflow.metrics.score_models"]


# ── Ordre des échecs ──────────────────────────────────────────────────────


def test_registries_are_saved_before_the_failure_is_raised() -> None:
    journal: List[str] = []
    failure = RuntimeError("1 contexte en échec")
    result = StepResult("score", 2, 1, failures={"c": "boom"}, failure_exception=failure)
    with pytest.raises(RuntimeError) as info:
        finish_step(result, _Registry(journal), outputs={"table": "handle"})
    assert journal == ["save"]
    # Le résultat voyage avec l'exception jusqu'au hook d'erreur
    assert info.value.step_result is result


def test_success_returns_handles_and_reporting_outputs() -> None:
    journal: List[str] = []
    values = finish_step(StepResult("x", 1, 1), _Registry(journal), outputs={"table": "handle"})
    assert journal == ["save"] and set(values) == {"table", "metrics", "artifacts"}


def test_a_never_blocking_step_does_not_raise_and_another_failure_can_be_raised() -> None:
    failed = StepResult("reference", 2, 1, failures={"products": "boom"})
    assert finish_step(failed, artifacts=False, failure=None)["metrics"]["units/failed"] == 1
    coverage = StepResult("coverage", 1, 1)
    with pytest.raises(RuntimeError) as info:
        finish_step(coverage, failure=failed)
    assert info.value.step_result is coverage


# ── Paramètres d'exécution ─────────────────────────────────────────────────


def test_n_jobs_is_resolved_by_the_hook_then_the_block_takes_precedence(monkeypatch) -> None:
    monkeypatch.setenv("NUM_CPU", "6")
    runtime = with_resolved_n_jobs({"N_JOBS": None, "FORCE_STEPS": ""})
    assert runtime == {"N_JOBS": 6, "FORCE_STEPS": ""}
    assert with_resolved_n_jobs({"N_JOBS": 2})["N_JOBS"] == 2
    assert n_jobs_of({"N_JOBS": 3}, runtime) == 3
    assert n_jobs_of({"N_JOBS": None}, runtime) == 6


def test_the_forcing_is_read_from_the_runtime_with_the_project_filters(monkeypatch) -> None:
    # Le forçage ne lit jamais l'environnement, seulement les paramètres d'exécution
    monkeypatch.setenv("FORCE_STEPS", "prepare")
    regions = ScopeFilter("regions", ("region",))
    force = force_spec({"FORCE_STEPS": "fit", "FORCE_SCOPE": {"REGIONS": "north"}}, scope_filters=(regions,))
    assert set(force.steps) == {"fit"} and force.scope_values("regions") == ("north",)


def test_before_node_run_overrides_the_runtime_input_only() -> None:
    hooks = RunHooks()
    assert hooks.before_node_run(node=None, inputs={"params:model": {}}) is None
    override = hooks.before_node_run(node=None, inputs={"params:runtime": {"N_JOBS": 4}})
    assert override == {"params:runtime": {"N_JOBS": 4}}


def test_the_project_hook_only_remembers_the_environment() -> None:
    hooks = RunHooks()
    context = SimpleNamespace(env="test")
    hooks.after_context_created(context)
    # Les réglages du runner (context.argo) viennent du hook d'argo-kedro (argo.yml)
    assert hooks._env == "test" and not hasattr(context, "argo")


def test_on_node_error_saves_the_reporting_outputs_of_the_failed_step() -> None:
    saved: Dict[str, Any] = {}

    class _Catalog:
        def save(self, name: str, value: Any) -> None:
            saved[name] = value

    error = RuntimeError("boom")
    error.step_result = StepResult("fit", 1, 0, failures={"E2017": "boom"})
    outputs = reporting_outputs("fit_models")
    node = SimpleNamespace(outputs=["models.fitted", *outputs.values()])
    RunHooks().on_node_error(error=error, node=node, catalog=_Catalog())
    assert set(saved) == set(outputs.values())
    assert saved[outputs["metrics"]]["units/failed"] == 1
    # Exception sans résultat d'étape : rien à sauvegarder
    RunHooks().on_node_error(error=ValueError("x"), node=node, catalog=_Catalog())


# ── Datasets et fabriques ──────────────────────────────────────────────────


def test_client_factory_dataset_drops_empty_secrets_and_never_describes_them() -> None:
    dataset = ClientFactoryDataset(
        factory="collections.OrderedDict", options={"a": 1},
        credentials={"subscription_key": "secret", "token": ""},
    )
    factory = dataset.load()
    assert isinstance(factory, ClientFactory)
    assert dict(factory()) == {"a": 1, "subscription_key": "secret"}
    assert "secret" not in repr(factory) and "secret" not in str(dataset._describe())
    assert pickle.loads(pickle.dumps(factory))() == factory()
    with pytest.raises(DatasetError):
        dataset.save(factory)


def test_connector_factory_follows_the_credentials(tmp_path) -> None:
    assert isinstance(connector_factory_for({"postgres": {}, "s3": {}}), CheckedConnectorFactory)
    factory = connector_factory_for({"file_root": str(tmp_path)})
    assert factory == pickle.loads(pickle.dumps(factory)) == FileConnectorFactory(str(tmp_path))
    catalogs = DuckLakeCatalogsDataset(credentials={"file_root": str(tmp_path)}).load()
    handle = catalogs.table(LOCATION)
    assert handle.location == LOCATION and handle.connector_factory == factory
    with pytest.raises(DatasetError):
        DuckLakeCatalogsDataset().save(catalogs)


def test_file_catalogs_are_written_and_read_back(tmp_path) -> None:
    pytest.importorskip("dt_ducklake_manager")
    catalogs = DuckLakeCatalogsDataset(credentials={"file_root": str(tmp_path)}).load()
    handle = catalogs.table(LOCATION)
    handle.upsert(pd.DataFrame({"region": ["north", "south"], "score": [0.1, 0.2]}), ["region"])
    assert handle.exists()
    assert len(handle.query(f"SELECT * FROM {handle.qualified_name}")) == 2
    assert (tmp_path / "models.sqlite").exists()


# ── Maintenance de fin de workflow ─────────────────────────────────────────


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
