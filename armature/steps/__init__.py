"""Generic pipeline steps and the run contract they share.

:mod:`armature.steps.result` holds the outcome of a step (:class:`StepResult`)
and the factories of the tracked runs of its units;
:mod:`armature.steps.maintenance` the maintenance step of the DuckLake
catalogs; :mod:`armature.steps.downloads` the download step of a ``statflows``
source (query planner protocol, incremental download, metrics, failure
policy); :mod:`armature.steps.serving` the rendering and transactional
publication of the served tables.

The download and serving steps are imported from their modules and not
re-exported here, so that importing :mod:`armature.steps` does not import
``statflows``' download machinery.
"""
# Importation des éléments d'intérêt du sous-module
# Résultat d'une étape et runs de ses unités
from .result import (
    MAX_FAILURE_CHARS,
    StepProgress,
    StepResult,
    UnitRun,
    UnitRuns,
    capturing,
    failure_message,
    mark,
    shared_runs,
)
# Maintenance des catalogues DuckLake
from .maintenance import run_maintenance

# Réexport des éléments d'intérêt du sous-module
__all__ = [
    # Résultat d'une étape et runs de ses unités
    "MAX_FAILURE_CHARS",
    "StepProgress",
    "StepResult",
    "UnitRun",
    "UnitRuns",
    "capturing",
    "failure_message",
    "mark",
    "shared_runs",
    # Maintenance des catalogues DuckLake
    "run_maintenance",
]
