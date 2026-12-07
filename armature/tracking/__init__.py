"""Run tracking of the pipelines: protocol, trackers, MLflow adapter, reports.

The report engine lives in :mod:`armature.tracking.report` and the registry of
the step-specific report content in :mod:`armature.tracking.sections`.
"""
# Importation des éléments d'intérêt du sous-module
# Protocole et objet nul
from .base import (
    RunTracker,
    NullTracker,
    NULL_TRACKER,
    CapturingTracker,
    RecordingTracker,
    ArtifactCollector,
    flatten_metrics,
    flatten_params,
    log_metrics_series,
    rekey_metrics,
    run_params,
)
# Implémentation MLflow (import de mlflow paresseux)
from .mlflow import (
    ActiveRunTracker,
    MlflowTracker,
    get_tracker,
)
# Registre des sections du rapport par étape
from .sections import SectionsRegistry

# Réexport des éléments d'intérêt du sous-module
__all__ = [
    # Protocole et objet nul
    "RunTracker",
    "NullTracker",
    "NULL_TRACKER",
    "CapturingTracker",
    "RecordingTracker",
    "ArtifactCollector",
    "flatten_metrics",
    "flatten_params",
    "log_metrics_series",
    "rekey_metrics",
    "run_params",
    # Implémentation MLflow
    "ActiveRunTracker",
    "MlflowTracker",
    "get_tracker",
    # Registre des sections du rapport
    "SectionsRegistry",
]
