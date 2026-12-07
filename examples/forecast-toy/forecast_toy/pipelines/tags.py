"""Tags of the Kedro nodes: what the Argo rendering reads from the pipelines.

* ``experiment.<name>`` — MLflow experiment of the task (exactly one per node);
* ``cadence.<name>`` — entry points running the node (``workflow.entry_points``
  of ``config/base/argo.yml`` names the same tags);
* ``mutex.<name>`` — Argo mutex serialising the tasks that carry it.

Machine types are declared in ``config/base/argo.yml`` (``machine_types``).
"""
# Importation des modules
# Modules de base
from typing import Tuple

# Expériences MLflow, préfixées par le projet (ressource partagée du serveur MLflow)
EXPERIMENT_MAINTENANCE = "experiment.forecast-toy-00-maintenance"
EXPERIMENT_SERIES = "experiment.forecast-toy-01-series"
EXPERIMENT_FORECASTS = "experiment.forecast-toy-02-forecasts"
EXPERIMENT_SERVING = "experiment.forecast-toy-03-serving"

# Points d'entrée planifiés : chaque nœud métier est exécuté à chaque cadence
CADENCES: Tuple[str, ...] = ("monthly", "quarterly", )
CADENCE_TAGS: Tuple[str, ...] = tuple(f"cadence.{name}" for name in CADENCES)

# Mutex : publication et maintenance jamais concurrentes entre deux workflows
MUTEX_SERVING = "mutex.forecast-toy-serving"
MUTEX_MAINTENANCE = "mutex.forecast-toy-maintenance"

# Types de machine (`machine_types` de `config/base/argo.yml`)
SMALL = "small"
COMPUTE = "compute"
