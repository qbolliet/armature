"""Forecasting step: one seasonal naive model per series.

The unit of work, and of freshness, is the series. For each stale series the
step evaluates the model on the last periods of the history (hold-out), fits it
on the whole history, then forecasts the next periods. The forecasts of one
origin (last observed period) are kept when a later origin is computed: the
table holds every vintage of the forecasts.

The step knows neither Kedro nor MLflow: it receives its inputs and the plan
of the units, and returns a :class:`~armature.steps.result.StepResult`.
"""
# Importation des modules
# Modules de base
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence

import numpy as np
import pandas as pd

# Socle
from armature.freshness import RegistryEntry, Unit, UnitPlan, plan_metrics, utc_now
from armature.parallel import parallel_map
from armature.steps.result import StepResult

# Modules du package
from forecast_toy.models.naive import (
    SeasonalNaiveForecaster,
    mean_absolute_error,
    mean_absolute_scaled_error,
)
from forecast_toy.steps.periods import format_period, period_start, to_period

# Nom de l'étape : registre de fraîcheur, forçage (`FORCE_STEPS`), rapport de run
STEP = "forecasts"
# Clé naturelle de la table des prévisions : une ligne par série, origine et horizon
PRIMARY_KEYS = ["SERIES", "ORIGIN", "HORIZON"]


# Tâche de prévision d'une série (sérialisable : exécutée dans un processus)
@dataclass(frozen=True)
class SeriesTask:
    """What the forecast of one series needs.

    Attributes:
        series: Series identifier.
        periods: Observed periods, oldest first (SDMX notation).
        values: Observations of these periods.
        model: The ``MODEL`` parameters (``SEASON_LENGTH``, ``DRIFT``).
        frequency: SDMX frequency code of the series.
        horizon: Number of periods forecast.
        holdout: Number of last periods held out to measure the accuracy.
    """

    series: str
    periods: Sequence[str]
    values: Sequence[float]
    model: Mapping[str, Any]
    frequency: str
    horizon: int
    holdout: int


# Résultat de la prévision d'une série
@dataclass
class SeriesOutcome:
    """Forecasts of one series, or the error that prevented them.

    Attributes:
        series: Series identifier.
        rows: Forecast rows (empty on failure).
        mae: Hold-out mean absolute error (``None`` when not measurable).
        mase: Hold-out mean absolute scaled error (``None`` when not measurable).
        error: Failure message, ``None`` on success.
    """

    series: str
    rows: List[Dict[str, Any]] = field(default_factory=list)
    mae: Optional[float] = None
    mase: Optional[float] = None
    error: Optional[str] = None


# Construction du modèle à partir des paramètres
def build_model(model: Mapping[str, Any]) -> SeasonalNaiveForecaster:
    """Build the model of the ``MODEL`` parameters.

    Args:
        model: ``SEASON_LENGTH`` and ``DRIFT``.

    Returns:
        The unfitted model.

    Examples:
        >>> build_model({"SEASON_LENGTH": 4, "DRIFT": True}).season_length
        4
    """
    return SeasonalNaiveForecaster(season_length=int(model["SEASON_LENGTH"]), drift=bool(model["DRIFT"]))


# Prévision d'une série (fonction de module : exécutée par les processus de calcul)
def forecast_series(task: SeriesTask) -> SeriesOutcome:
    """Evaluate, fit and forecast one series; never raises.

    Args:
        task: The series and the forecast settings.

    Returns:
        The forecast rows and the hold-out accuracy, or the error message.

    Examples:
        >>> task = SeriesTask("S1", ["2024-Q1", "2024-Q2", "2024-Q3"], [1.0, 2.0, 3.0],
        ...                   {"SEASON_LENGTH": 1, "DRIFT": False}, "Q", horizon=2, holdout=1)
        >>> outcome = forecast_series(task)
        >>> [row["TIME_PERIOD"] for row in outcome.rows], outcome.mae
        (['2024-Q4', '2025-Q1'], 1.0)
    """
    try:
        values = np.asarray(task.values, dtype=float)
        season = int(task.model["SEASON_LENGTH"])
        # Exactitude sur les dernières périodes, modèle ajusté sans elles
        mae = mase = None
        if task.holdout > 0 and values.size - task.holdout >= season:
            train, test = values[:-task.holdout], values[-task.holdout:]
            predicted = build_model(task.model).fit(train).predict(task.holdout)
            mae = mean_absolute_error(test, predicted)
            mase = mean_absolute_scaled_error(test, predicted, train, season)
        # Prévision depuis la dernière période observée (origine)
        forecasts = build_model(task.model).fit(values).predict(task.horizon)
        origin = to_period(task.periods[-1], task.frequency)
        rows = [
            {
                "SERIES": task.series,
                "ORIGIN": format_period(origin, task.frequency),
                "HORIZON": step,
                "TIME_PERIOD": format_period(origin + step, task.frequency),
                "FORECAST": float(value),
                "HOLDOUT_MAE": mae,
                "HOLDOUT_MASE": mase,
            }
            for step, value in enumerate(forecasts, start=1)
        ]
        return SeriesOutcome(task.series, rows, mae, mase)
    except Exception as exc:  # une série en échec n'arrête pas les autres
        return SeriesOutcome(task.series, error=f"{type(exc).__name__}: {exc}")


# Identifiant et dernière période de chaque série observée
def series_frames(observations: pd.DataFrame, keys: Sequence[str]) -> Dict[str, pd.DataFrame]:
    """Split the observations by series, sorted by period.

    Args:
        observations: Rows with the ``keys`` columns, ``TIME_PERIOD`` and ``OBS_VALUE``.
        keys: Columns identifying a series, joined by ``.`` into its identifier.

    Returns:
        Series identifier → its observations, without missing values, oldest first.

    Examples:
        >>> frame = pd.DataFrame({"series": ["A", "A"], "TIME_PERIOD": ["2024-Q2", "2024-Q1"],
        ...                       "OBS_VALUE": [2.0, 1.0]})
        >>> series_frames(frame, ["series"])["A"]["OBS_VALUE"].tolist()
        [1.0, 2.0]
    """
    frame = observations.dropna(subset=["OBS_VALUE"]).copy()
    frame["SERIES"] = frame[list(keys)].astype(str).agg(".".join, axis=1)
    return {
        str(series): group.sort_values("TIME_PERIOD")[["TIME_PERIOD", "OBS_VALUE"]].reset_index(drop=True)
        for series, group in frame.groupby("SERIES", sort=True)
    }


# Marque amont de chaque série : début de sa dernière période observée
def upstream_marks(frames: Mapping[str, pd.DataFrame], frequency: str) -> Dict[Unit, Any]:
    """Return the upstream instant of each series for the freshness decision.

    Args:
        frames: Observations by series (see :func:`series_frames`).
        frequency: SDMX frequency code.

    Returns:
        Unit → start of its last observed period (a later period refits the series).
    """
    return {
        Unit.of(series=series): period_start(frame["TIME_PERIOD"].iloc[-1], frequency)
        for series, frame in frames.items()
        if not frame.empty
    }


# Étape : prévision des séries périmées
def fit_forecasts(
    frames: Mapping[str, pd.DataFrame],
    plans: Mapping[Unit, UnitPlan],
    table: Any,
    registry: Any,
    *,
    params: Mapping[str, Any],
    requested: Mapping[str, str],
    marks: Mapping[Unit, Any],
    n_jobs: int = 1,
    run_id: Optional[str] = None,
) -> StepResult:
    """Forecast the stale series and write their forecasts.

    Rules shared by every step: the write is idempotent (upsert on the
    natural key), the freshness only moves for the series written, with the
    instant captured before the computation, and a failed series does not stop
    the others (its failure is collected, then raised by the node).

    Args:
        frames: Observations by series (see :func:`series_frames`).
        plans: Plan of the stale series (see ``units_to_compute``).
        table: Handle of the forecasts table (``upsert``).
        registry: Freshness registry of the step.
        params: The ``forecasts`` parameters (``MODEL``, ``FREQUENCY``,
            ``HORIZON``, ``HOLDOUT``).
        requested: Fingerprints recorded for the series written.
        marks: Upstream instant per series (see :func:`upstream_marks`).
        n_jobs: Number of worker processes.
        run_id: Workflow identifier recorded on the DuckLake snapshot.

    Returns:
        The step result: hold-out accuracy and freshness metrics, failures by series.
    """
    started = utc_now()  # capturé AVANT le calcul : une écriture concurrente n'est pas perdue
    units = list(plans)
    tasks = [
        SeriesTask(
            series=str(unit.get("series")),
            periods=frames[str(unit.get("series"))]["TIME_PERIOD"].tolist(),
            values=frames[str(unit.get("series"))]["OBS_VALUE"].tolist(),
            model=dict(params["MODEL"]),
            frequency=str(params["FREQUENCY"]),
            horizon=int(params["HORIZON"]),
            holdout=int(params["HOLDOUT"]),
        )
        for unit in units
    ]
    outcomes: Dict[int, SeriesOutcome] = dict(parallel_map(forecast_series, tasks, n_jobs)) if tasks else {}
    failures = {outcomes[i].series: str(outcomes[i].error) for i in outcomes if outcomes[i].error}
    succeeded = [i for i in sorted(outcomes) if outcomes[i].error is None]
    rows = [row for i in succeeded for row in outcomes[i].rows]
    written: List[int] = []
    if rows:
        try:
            table.upsert(
                pd.DataFrame(rows), PRIMARY_KEYS, run_id=run_id,
                commit_message=f"fit_forecasts: {len(succeeded)} series",
            )
            written = succeeded
        except Exception as exc:  # écriture refusée : aucune série n'avance
            failures.update({outcomes[i].series: f"write: {exc}" for i in succeeded})
    # Fraîcheur : seules les séries écrites avancent
    for i in written:
        unit = units[i]
        registry.upsert(RegistryEntry(
            unit, started, upstream_watermark=marks.get(unit), fingerprints=dict(requested),
            reason=plans[unit].reason, extra={"n_rows": len(outcomes[i].rows)},
        ))
    metrics: Dict[str, float] = dict(plan_metrics(plans, len(frames)))
    metrics["forecasts/units/n_written"] = float(len(written))
    maes = [outcomes[i].mae for i in written if outcomes[i].mae is not None]
    mases = [outcomes[i].mase for i in written if outcomes[i].mase is not None]
    if maes:
        metrics["forecasts/holdout/mae_mean"] = float(np.mean(maes))
    if mases:
        metrics["forecasts/holdout/mase_mean"] = float(np.mean(mases))
        metrics["forecasts/holdout/mase_max"] = float(np.max(mases))
    return StepResult(
        STEP, n_units_planned=len(units), n_units_succeeded=len(written), failures=failures,
        metrics=metrics, units_label="séries",
    )
