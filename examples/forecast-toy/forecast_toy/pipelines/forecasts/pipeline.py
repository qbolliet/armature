"""Pipeline of the forecasts stage."""
# Importation des modules
# Modules de base
from typing import Any, Mapping, Optional

# Kedro et argo-kedro
from argo_kedro.pipeline import Node
from kedro.pipeline import Pipeline

# Socle
from armature.kedro.nodes import reporting_outputs

# Modules du package
from forecast_toy.pipelines.forecasts.nodes import NODE, fit_forecasts_node
from forecast_toy.pipelines.tags import CADENCE_TAGS, COMPUTE, EXPERIMENT_FORECASTS


# Fonction de création du pipeline
def create_pipeline(parameters: Optional[Mapping[str, Any]] = None) -> Pipeline:
    """Create the pipeline of the forecasts stage.

    Args:
        parameters: Project parameters (unused: one node whatever the configuration).

    Returns:
        The pipeline.
    """
    return Pipeline([
        Node(
            fit_forecasts_node,
            inputs={
                "observations": "series.observations",
                "catalogs": "ducklake.catalogs",
                "registry": "state.forecasts",
                "forecasts": "params:forecasts",
                "runtime": "params:runtime",
                "tracking": "params:tracking",
            },
            outputs={"table": "forecasts.table", **reporting_outputs(NODE)},
            name=NODE,
            tags=[EXPERIMENT_FORECASTS, *CADENCE_TAGS],
            machine_type=COMPUTE,
        )
    ])
