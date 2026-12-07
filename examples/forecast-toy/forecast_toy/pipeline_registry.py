"""Pipelines of the project: one per stage, the whole DAG, one per cadence.

The DuckLake maintenance closes every workflow (exit handler, tag ``onexit``),
whatever the outcome of the other tasks; its mutex serialises two maintenances
of the same catalogs.
"""
# Importation des modules
# Modules de base
from typing import Any, Dict, Mapping, Optional

# Kedro et argo-kedro
from argo_kedro.pipeline import sum_pipelines
from kedro.pipeline import Pipeline

# Socle
from armature.kedro.pipelines import maintenance

# Modules du package
from forecast_toy.pipelines import forecasts, serving, series
from forecast_toy.pipelines.tags import (
    CADENCES,
    EXPERIMENT_MAINTENANCE,
    MUTEX_MAINTENANCE,
    SMALL,
)
from forecast_toy.reporting import SECTIONS

# Pipelines métier, dans l'ordre du DAG
STAGES = {"series": series, "forecasts": forecasts, "serving": serving}


# Fonction d'enregistrement des pipelines
def register_pipelines(parameters: Optional[Mapping[str, Any]] = None) -> Dict[str, Pipeline]:
    """Register the pipelines of the project.

    Args:
        parameters: Project parameters (loaded from the configuration when ``None``).

    Returns:
        One pipeline per stage, ``maintenance``, ``__default__`` (every node)
        and one pipeline per cadence (nodes carrying its tag).
    """
    from armature.kedro.config import load_parameters

    parameters = parameters if parameters is not None else load_parameters()
    pipelines = {name: module.create_pipeline(parameters) for name, module in STAGES.items()}
    pipelines["maintenance"] = maintenance.create_pipeline(
        sections=SECTIONS, tags=(EXPERIMENT_MAINTENANCE, MUTEX_MAINTENANCE), machine_type=SMALL,
    )
    # `sum_pipelines` et non `+` : l'addition de Kedro défait les tâches fusionnées d'argo-kedro
    default = sum_pipelines(pipelines.values())
    pipelines["__default__"] = default
    for cadence in CADENCES:
        pipelines[cadence] = default.only_nodes_with_tags(f"cadence.{cadence}")
    return pipelines
