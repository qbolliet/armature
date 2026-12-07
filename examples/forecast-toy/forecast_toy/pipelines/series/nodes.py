"""Node of the series stage: deterministic simulation.

The node decides which series are stale (first run, simulation parameters
changed, forcing), calls the simulation step, then saves the registry,
publishes the run report and raises the failure, in this order.
"""
# Importation des modules
# Modules de base
from typing import Any, Dict, Mapping

# Socle
from armature.freshness import FreshnessRegistry, Unit, fingerprint, units_to_compute
from armature.kedro.datasets import DuckLakeCatalogs
from armature.kedro.nodes import finish_step, force_spec, node_reporting, run_id

# Modules du package
from forecast_toy.freshness_scope import SCOPE_FILTERS
from forecast_toy.locations import location
from forecast_toy.reporting import SECTIONS
from forecast_toy.steps.series import STEP, simulate_series

# Nom du nœud (et de la tâche Argo, et du run MLflow)
NODE = "simulate_series"


# Nœud : simulation des séries
def simulate_series_node(
    catalogs: DuckLakeCatalogs,
    registry: FreshnessRegistry,
    series: Mapping[str, Any],
    runtime: Mapping[str, Any],
    tracking: Mapping[str, Any],
) -> Dict[str, Any]:
    """Simulate the stale series and write them into the observations table.

    Args:
        catalogs: Factory of the written handles (``ducklake.catalogs``).
        registry: Freshness registry of the series (``state.series``).
        series: The ``series`` parameters (``LOCATION``, ``SIMULATION``).
        runtime: ``runtime`` parameters (forcing).
        tracking: ``tracking`` parameters (report of the run).

    Returns:
        ``table`` (handle of the observations), ``metrics`` and ``artifacts``.

    Raises:
        RuntimeError: If a series failed, once the registry and the report are saved.
    """
    reporting = node_reporting(NODE, tracking, sections=SECTIONS)
    simulation = series["SIMULATION"]
    planned = [Unit.of(series=str(name)) for name in simulation["SERIES"]]
    # Empreinte de toute la simulation : un paramètre modifié simule à nouveau chaque série
    requested = {"simulation": fingerprint("simulation", dict(simulation))}
    plans = units_to_compute(
        planned, registry, {}, requested, force_spec(runtime, scope_filters=SCOPE_FILTERS), step=STEP,
    )
    table = catalogs.table(location(series))
    result = simulate_series(plans, table, registry, params=series, requested=requested, run_id=run_id())
    return finish_step(result, registry, outputs={"table": table}, reporting=reporting)
