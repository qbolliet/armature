"""Pipeline of the series stage."""
# Importation des modules
# Modules de base
from typing import Any, Mapping, Optional

# Kedro et argo-kedro
from argo_kedro.pipeline import Node
from kedro.pipeline import Pipeline

# Socle
from armature.kedro.nodes import reporting_outputs

# Modules du package
from forecast_toy.pipelines.series.nodes import NODE, simulate_series_node
from forecast_toy.pipelines.tags import CADENCE_TAGS, EXPERIMENT_SERIES, SMALL


# Fonction de création du pipeline
def create_pipeline(parameters: Optional[Mapping[str, Any]] = None) -> Pipeline:
    """Create the pipeline of the series stage.

    Args:
        parameters: Project parameters (unused: one node whatever the configuration).

    Returns:
        The pipeline.
    """
    return Pipeline([
        Node(
            simulate_series_node,
            inputs={
                "catalogs": "ducklake.catalogs",
                "registry": "state.series",
                "series": "params:series",
                "runtime": "params:runtime",
                "tracking": "params:tracking",
            },
            outputs={"table": "series.observations", **reporting_outputs(NODE)},
            name=NODE,
            tags=[EXPERIMENT_SERIES, *CADENCE_TAGS],
            machine_type=SMALL,
        )
    ])
