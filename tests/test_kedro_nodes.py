"""Mécanique commune des nœuds Kedro : sorties de suivi, ordre des échecs, hooks."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, List

import pandas as pd
import pytest

from armature.freshness import ScopeFilter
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
from armature.steps.result import StepResult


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
