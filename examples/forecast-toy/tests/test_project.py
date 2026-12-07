"""Tests of the project wiring: pipelines, tags, commands and rendered files.

The commands run in a subprocess, as in the CI: ``kedro forecast
config-check`` on the ``test`` and ``cloud`` environments, ``render-argo
--check`` (DAG of the chart up to date) and ``methodology check`` (lock up to
date with the model code).
"""
# Importation des modules
from pathlib import Path

import pytest

from conftest import run_command, succeeded
from forecast_toy.pipeline_registry import register_pipelines
from forecast_toy.pipelines.tags import CADENCE_TAGS

# Nœuds métier : un run MLflow chacun, dans son expérience
BUSINESS_NODES = {"simulate_series", "fit_forecasts", "publish_serving"}


@pytest.fixture(scope="module")
def pipelines():
    """Pipelines of the project, parameters of the base environment."""
    return register_pipelines()


def test_every_node_has_exactly_one_experiment(pipelines) -> None:
    for node in pipelines["__default__"].nodes:
        experiments = [tag for tag in node.tags if tag.startswith("experiment.")]
        assert len(experiments) == 1, node.name
        assert experiments[0].startswith("experiment.forecast-toy-"), node.name


def test_every_business_node_runs_at_every_cadence(pipelines) -> None:
    nodes = {node.name: node for node in pipelines["__default__"].nodes}
    assert BUSINESS_NODES <= set(nodes)
    for name in BUSINESS_NODES:
        assert set(CADENCE_TAGS) <= set(nodes[name].tags), name
    for cadence in CADENCE_TAGS:
        names = {node.name for node in pipelines[cadence.split(".", 1)[1]].nodes}
        assert BUSINESS_NODES <= names


def test_the_maintenance_closes_the_workflow(pipelines) -> None:
    (node,) = pipelines["maintenance"].nodes
    assert "onexit" in node.tags


@pytest.mark.parametrize("environment", ["test", "cloud"])
def test_the_catalog_designates_what_the_parameters_describe(environment: str, tmp_path: Path) -> None:
    output = succeeded(run_command(tmp_path, "-m", "kedro", "forecast", "config-check", "-e", environment))
    assert "consistent with the parameters" in output


def test_the_rendered_dag_is_up_to_date(tmp_path: Path) -> None:
    assert "up to date" in succeeded(run_command(tmp_path, "-m", "kedro", "forecast", "render-argo", "--check"))


def test_the_methodology_lock_is_up_to_date(tmp_path: Path) -> None:
    succeeded(run_command(tmp_path, "-m", "kedro", "forecast", "methodology", "check"))
