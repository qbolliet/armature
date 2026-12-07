"""Node of the forecasts stage.

The unit of freshness is the series. A series is forecast again when:

* it was never forecast (``first``);
* its last observed period moved forward (``new_data``);
* the model parameters, or the revision of the methodology lock, changed
  (``fingerprint``);
* it is in the scope of a one-off forcing (``forced``).
"""
# Importation des modules
# Modules de base
from typing import Any, Dict, Mapping

# Socle
from armature.ducklake import DuckLakeTable
from armature.freshness import FreshnessRegistry, fingerprint, units_to_compute
from armature.kedro.datasets import DuckLakeCatalogs
from armature.kedro.nodes import finish_step, force_spec, n_jobs_of, node_reporting, run_id

# Modules du package
from forecast_toy.freshness_scope import SCOPE_FILTERS
from forecast_toy.locations import location
from forecast_toy.methodology import LOCK, NAIVE_FORECAST
from forecast_toy.reporting import SECTIONS
from forecast_toy.steps.forecasts import STEP, fit_forecasts, series_frames, upstream_marks

# Nom du nœud (et de la tâche Argo, et du run MLflow)
NODE = "fit_forecasts"


# Nœud : prévision des séries périmées
def fit_forecasts_node(
    observations: DuckLakeTable,
    catalogs: DuckLakeCatalogs,
    registry: FreshnessRegistry,
    forecasts: Mapping[str, Any],
    runtime: Mapping[str, Any],
    tracking: Mapping[str, Any],
) -> Dict[str, Any]:
    """Forecast the stale series and write their forecasts.

    Args:
        observations: Handle of the observations table (``series.observations``).
        catalogs: Factory of the written handles (``ducklake.catalogs``).
        registry: Freshness registry of the forecasts (``state.forecasts``).
        forecasts: The ``forecasts`` parameters.
        runtime: ``runtime`` parameters (forcing, number of processes).
        tracking: ``tracking`` parameters (report of the run).

    Returns:
        ``table`` (handle of the forecasts), ``metrics`` and ``artifacts``.

    Raises:
        RuntimeError: If a series failed, once the registry and the report are saved.
    """
    reporting = node_reporting(NODE, tracking, sections=SECTIONS)
    frequency = str(forecasts["FREQUENCY"])
    # Lecture des observations : une table par projet, lue en entier (séries courtes)
    frames = series_frames(
        observations.query(f"SELECT * FROM {observations.qualified_name}"), forecasts["SERIES_KEYS"],
    )
    marks = upstream_marks(frames, frequency)
    # Empreinte : paramètres du modèle et révision du verrou méthodologique
    model = LOCK.revised(NAIVE_FORECAST, {
        "MODEL": dict(forecasts["MODEL"]), "HORIZON": forecasts["HORIZON"], "HOLDOUT": forecasts["HOLDOUT"],
    })
    requested = {NAIVE_FORECAST: fingerprint(NAIVE_FORECAST, model)}
    plans = units_to_compute(
        list(marks), registry, marks, requested, force_spec(runtime, scope_filters=SCOPE_FILTERS), step=STEP,
    )
    table = catalogs.table(location(forecasts))
    result = fit_forecasts(
        frames, plans, table, registry, params=forecasts, requested=requested, marks=marks,
        n_jobs=n_jobs_of(forecasts, runtime), run_id=run_id(),
    )
    return finish_step(result, registry, outputs={"table": table}, reporting=reporting)
