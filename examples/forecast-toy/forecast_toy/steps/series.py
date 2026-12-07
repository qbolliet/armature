"""Simulation step: deterministic series standing for a statistical source.

Each configured series is a level, a linear trend, a seasonal pattern and a
Gaussian noise drawn from a generator seeded by the series identifier: two
runs with the same parameters write the same observations. The observations
follow the layout of a downloaded SDMX series (``series``, ``TIME_PERIOD``,
``OBS_VALUE``), so that a download step can replace this one without changing
the forecasting step.

The unit of work, and of freshness, is the series; a series is simulated again
only when the simulation parameters change (or on forcing).
"""
# Importation des modules
# Modules de base
from __future__ import annotations

import zlib
from typing import Any, Dict, List, Mapping, Optional

import numpy as np
import pandas as pd

# Socle
from armature.freshness import RegistryEntry, Unit, UnitPlan, plan_metrics, utc_now
from armature.steps.result import StepResult

# Modules du package
from forecast_toy.steps.periods import format_period, to_period

# Nom de l'étape : registre de fraîcheur, forçage (`FORCE_STEPS`), rapport de run
STEP = "series"
# Clé naturelle de la table des observations
PRIMARY_KEYS = ["series", "TIME_PERIOD"]


# Simulation d'une série
def simulate_one(
    series: str,
    spec: Mapping[str, Any],
    *,
    frequency: str,
    start: str,
    n_periods: int,
    seed: int,
) -> pd.DataFrame:
    """Simulate the observations of one series.

    Args:
        series: Series identifier (also seeds its noise).
        spec: ``LEVEL``, ``TREND`` (per period), ``SEASONALITY`` (one value
            per period of the season) and ``NOISE`` (standard deviation).
        frequency: SDMX frequency code.
        start: First period, in SDMX notation.
        n_periods: Number of periods.
        seed: Seed shared by every series.

    Returns:
        The observations: ``series``, ``TIME_PERIOD``, ``OBS_VALUE``.

    Examples:
        >>> frame = simulate_one("S1", {"LEVEL": 10.0, "TREND": 1.0, "SEASONALITY": [0.0], "NOISE": 0.0},
        ...                      frequency="Q", start="2024-Q1", n_periods=2, seed=0)
        >>> frame["TIME_PERIOD"].tolist(), frame["OBS_VALUE"].tolist()
        (['2024-Q1', '2024-Q2'], [10.0, 11.0])
    """
    # Générateur propre à la série : résultat indépendant de l'ordre des séries
    rng = np.random.default_rng([int(seed), zlib.crc32(series.encode("utf-8"))])
    steps = np.arange(int(n_periods))
    season = np.asarray(spec.get("SEASONALITY") or [0.0], dtype=float)
    values = (
        float(spec["LEVEL"]) + float(spec["TREND"]) * steps + season[steps % season.size]
        + rng.normal(0.0, float(spec["NOISE"]), steps.size)
    )
    origin = to_period(start, frequency)
    periods = [format_period(origin + int(step), frequency) for step in steps]
    return pd.DataFrame({"series": series, "TIME_PERIOD": periods, "OBS_VALUE": values})


# Étape : simulation des séries périmées
def simulate_series(
    plans: Mapping[Unit, UnitPlan],
    table: Any,
    registry: Any,
    *,
    params: Mapping[str, Any],
    requested: Mapping[str, str],
    run_id: Optional[str] = None,
) -> StepResult:
    """Simulate the stale series and write their observations.

    Args:
        plans: Plan of the stale series (see ``units_to_compute``).
        table: Handle of the observations table (``upsert``).
        registry: Freshness registry of the step.
        params: The ``series`` parameters (``SIMULATION`` block).
        requested: Fingerprints recorded for the series written.
        run_id: Workflow identifier recorded on the DuckLake snapshot.

    Returns:
        The step result: rows written and freshness metrics, failures by series.
    """
    started = utc_now()  # capturé AVANT le calcul : une écriture concurrente n'est pas perdue
    simulation = params["SIMULATION"]
    frames: Dict[Unit, pd.DataFrame] = {}
    failures: Dict[str, str] = {}
    for unit in plans:
        series = str(unit.get("series"))
        try:
            frames[unit] = simulate_one(
                series, simulation["SERIES"][series], frequency=str(simulation["FREQUENCY"]),
                start=str(simulation["START"]), n_periods=int(simulation["N_PERIODS"]),
                seed=int(simulation["SEED"]),
            )
        except Exception as exc:  # une série en échec n'arrête pas les autres
            failures[series] = f"{type(exc).__name__}: {exc}"
    written: List[Unit] = []
    if frames:
        try:
            table.upsert(
                pd.concat(frames.values(), ignore_index=True), PRIMARY_KEYS, run_id=run_id,
                commit_message=f"simulate_series: {len(frames)} series",
            )
            written = list(frames)
        except Exception as exc:  # écriture refusée : aucune série n'avance
            failures.update({str(unit.get("series")): f"write: {exc}" for unit in frames})
    # Fraîcheur : seules les séries écrites avancent
    for unit in written:
        registry.upsert(RegistryEntry(
            unit, started, fingerprints=dict(requested), reason=plans[unit].reason,
            extra={"n_rows": len(frames[unit])},
        ))
    metrics: Dict[str, float] = dict(plan_metrics(plans, len(simulation["SERIES"])))
    metrics["series/rows_written"] = float(sum(len(frames[unit]) for unit in written))
    return StepResult(
        STEP, n_units_planned=len(plans), n_units_succeeded=len(written), failures=failures,
        metrics=metrics, units_label="séries",
    )
