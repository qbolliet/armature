"""Pipeline of the end-of-workflow maintenance of the DuckLake catalogs.

:func:`create_pipeline` builds the single node of the maintenance, which runs
as the exit handler of every scheduled workflow (tag ``onexit``), whatever the
outcome of the other tasks. The project hands it what only it knows: the
registry of the report sections, the tags of the node (experiment of its
run, mutex serialising two maintenances of the same catalogs) and the
machine type of its pod. The datasets it reads and writes follow the
conventions of :mod:`armature.kedro` (``ducklake.catalogs``,
``state.cursors``, ``params:maintenance``, ``params:tracking``,
``mlflow.metrics.maintain_ducklake``).
"""
# Importation des modules
from __future__ import annotations
# Modules de base
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import functools
from typing import Any, Dict, Mapping, Optional, Sequence

# Kedro et argo-kedro
from argo_kedro.pipeline import Node
from kedro.pipeline import Pipeline

# Modules du package
from armature.freshness import FreshnessRegistry
from armature.tracking.publish import (
    CONTEXT_KEY,
    DEFAULT_STALE_DESCRIPTION,
    active_run_id,
    close_stale_runs,
)
from armature.kedro.nodes import ON_EXIT, finish_step, node_reporting, reporting_outputs
from armature.steps.maintenance import run_maintenance
from armature.tracking.sections import SectionsRegistry

# Métrique du nombre de runs orphelins clos par la maintenance
STALE_RUNS_METRIC = "mlflow/stale_runs_closed"
# Nom du nœud (et de la tâche Argo, et du run MLflow) de la maintenance
NODE_NAME = "maintain_ducklake"


# Nœud : maintenance des catalogues
def maintain_ducklake(
    catalogs: Any,
    maintenance: Mapping[str, Any],
    tracking: Mapping[str, Any],
    cursors: Optional[FreshnessRegistry] = None,
    *,
    sections: SectionsRegistry,
) -> Dict[str, Any]:
    """Maintain the DuckLake catalogs listed in the parameters, then close the stale runs.

    The node has no data input: it runs at the end of every workflow, whether
    the other tasks succeeded or not. It compacts the tables written recently,
    expires the old snapshots, deletes the files nothing references and, on the
    weekly day, vacuums and backs up the PostgreSQL databases of the catalogs.
    Every other task of the workflow is over by then, so a run of the workflow
    still ``RUNNING`` belongs to a killed pod (out of memory, deadline): it is
    closed ``FAILED`` with the description ``tracking.STALE_RUNS.DESCRIPTION``,
    in the experiments ``tracking.STALE_RUNS.EXPERIMENTS`` (the run of the
    maintenance itself excepted), when ``maintenance.STALE_RUNS.ENABLED`` is
    true. The closing comes last, so that a failed maintenance never leaves
    orphan runs behind.

    Args:
        catalogs: Factory of the catalog connectors (``ducklake.catalogs``).
        cursors: Registry of the cursors of the downstream steps
            (``state.cursors``, read only: no step outputs it, so the node
            keeps no upstream dependency); the expiry of a catalog never
            passes its oldest cursor.
        maintenance: The ``maintenance`` parameters (``STALE_RUNS.ENABLED`` and
            ``STALE_RUNS.MIN_AGE_MINUTES`` included).
        tracking: The ``tracking`` parameters (``STALE_RUNS``; the workflow
            identifier in the ``CONTEXT`` injected by the run hook).
        sections: Registry giving the key figures and sections of the report
            of each step, declared by the project.

    Returns:
        ``metrics``.

    Raises:
        RuntimeError: Once the report is published, when every operation
            attempted on a catalog failed.

    Examples:
        >>> maintain_ducklake(None, {"CATALOGS": []}, {}, sections=SectionsRegistry())["metrics"]["units/planned"]
        0.0
    """
    reporting = node_reporting(NODE_NAME, tracking, sections=sections)
    result = run_maintenance(
        catalogs,
        params=maintenance,
        tracker=reporting.step_tracker,
        now=datetime.now(timezone.utc),
        cursors=cursors,
    )

    # Runs orphelins de l'exécution : tâches tuées avant d'avoir fermé leur run
    stale = dict((tracking or {}).get("STALE_RUNS") or {})
    stale_options = dict((maintenance or {}).get("STALE_RUNS") or {})
    closed = 0
    if stale_options.get("ENABLED", True):
        # Âge minimal propre à la maintenance, à défaut celui du suivi
        min_age = stale_options.get("MIN_AGE_MINUTES", stale.get("MIN_AGE_MINUTES", 0))
        closed = close_stale_runs(
            ((tracking or {}).get(CONTEXT_KEY) or {}).get("workflow_id"),
            list(stale.get("EXPERIMENTS") or []),
            timedelta(minutes=float(min_age)),
            description=str(stale.get("DESCRIPTION") or DEFAULT_STALE_DESCRIPTION),
            exclude_run_id=active_run_id(),
        )
    metrics = {STALE_RUNS_METRIC: float(closed)}
    reporting.step_tracker.log_metrics(metrics)
    result = replace(result, metrics={**result.metrics, **metrics}, reportable=True)
    return finish_step(result, artifacts=False, reporting=reporting)


# Fonction de construction du pipeline de maintenance
def create_pipeline(
    *,
    sections: SectionsRegistry,
    tags: Sequence[str] = (),
    machine_type: Optional[str] = None,
) -> Pipeline:
    """Create the ``maintenance`` pipeline: the end-of-workflow task.

    Its single node carries no entry-point tag: it belongs to no scheduled
    entry point but runs as their exit handler (``onexit`` tag, always added);
    the project serialises it with a mutex tag, since two maintenances must
    never run on one catalog at once.

    Args:
        sections: Registry giving the key figures and sections of the report
            of each step, declared by the project.
        tags: Tags of the node declared by the project (experiment of its run,
            mutex), added to ``onexit``.
        machine_type: Machine type of its pod, a key of the ``machine_types``
            of the Argo configuration (the default machine type when ``None``).

    Returns:
        The pipeline, made of the node ``maintain_ducklake``.

    Examples:
        >>> pipeline = create_pipeline(sections=SectionsRegistry(), tags=["experiment.ops"])
        >>> [node.name for node in pipeline.nodes], sorted(pipeline.nodes[0].tags)
        (['maintain_ducklake'], ['experiment.ops', 'onexit'])
    """
    # Registre des sections lié au nœud : Kedro n'appelle la fonction qu'avec ses entrées
    node_function = functools.update_wrapper(
        functools.partial(maintain_ducklake, sections=sections), maintain_ducklake
    )
    return Pipeline(
        [
            Node(
                node_function,
                inputs={
                    "catalogs": "ducklake.catalogs",
                    "cursors": "state.cursors",
                    "maintenance": "params:maintenance",
                    "tracking": "params:tracking",
                },
                outputs={"metrics": reporting_outputs(NODE_NAME)["metrics"]},
                name=NODE_NAME,
                tags=[*tags, ON_EXIT],
                machine_type=machine_type,
            )
        ]
    )
