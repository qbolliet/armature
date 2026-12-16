"""Generic pipeline steps and the run contract they share.

:mod:`armature.steps.result` holds the outcome of a step (:class:`StepResult`)
and the factories of the tracked runs of its units;
:mod:`armature.steps.maintenance` the maintenance step of the DuckLake
catalogs; :mod:`armature.steps.downloads` the download step of a ``statflows``
source (query planner protocol, incremental download, metrics, failure
policy); :mod:`armature.steps.serving` the rendering and transactional
publication of the served tables.

Only the run contract belongs to the core of the package. The other steps need
an extra (``ducklake`` for the maintenance and the publication, ``downloads``
for the download step) and are imported from their modules;
``armature.steps.run_maintenance`` is resolved on first use.
"""
# Importation des modules
# Modules de base
from importlib import import_module
from typing import Any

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
    # Maintenance des catalogues DuckLake (extra `ducklake`)
    "run_maintenance",
]


# Fonction de résolution différée de l'étape de maintenance
def __getattr__(name: str) -> Any:
    """Resolve ``run_maintenance`` on first use.

    The module of the step needs the ``ducklake`` extra: importing it with the
    package would load the DuckLake modules into every project, those without
    DuckLake included.

    Args:
        name: Attribute name.

    Returns:
        The attribute.

    Raises:
        AttributeError: If the package has no such attribute.
    """
    if name == "run_maintenance":
        return import_module("armature.steps.maintenance").run_maintenance
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
