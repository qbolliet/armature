"""Pipeline of the serving stage."""
# Importation des modules
# Modules de base
from typing import Any, Mapping, Optional

# Kedro et argo-kedro
from argo_kedro.pipeline import Node
from kedro.pipeline import Pipeline

# Socle
from armature.kedro.nodes import reporting_outputs

# Modules du package
from forecast_toy.pipelines.serving.nodes import NODE, publish_serving_node
from forecast_toy.pipelines.tags import CADENCE_TAGS, EXPERIMENT_SERVING, MUTEX_SERVING, SMALL


# Fonction de création du pipeline
def create_pipeline(parameters: Optional[Mapping[str, Any]] = None) -> Pipeline:
    """Create the pipeline of the serving stage.

    Args:
        parameters: Project parameters (unused: one node whatever the configuration).

    Returns:
        The pipeline.
    """
    return Pipeline([
        Node(
            publish_serving_node,
            inputs={
                "observations": "series.observations",
                "forecasts_table": "forecasts.table",
                "catalogs": "ducklake.catalogs",
                "series": "params:series",
                "forecasts": "params:forecasts",
                "serving": "params:serving",
                "tracking": "params:tracking",
            },
            outputs={"catalog": "serving.tables", **reporting_outputs(NODE)},
            name=NODE,
            tags=[EXPERIMENT_SERVING, MUTEX_SERVING, *CADENCE_TAGS],
            machine_type=SMALL,
        )
    ])
