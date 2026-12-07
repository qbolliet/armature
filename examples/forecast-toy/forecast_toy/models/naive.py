"""Seasonal naive forecasting model and its accuracy measures.

This module is the methodology of the project: its code is fingerprinted by
the methodology lock (``methodology.lock``), so that any change of the model
is detected and must be declared (``--bump`` when the forecasts change,
``--accept`` when they do not). It depends on numpy only, never on Kedro, MLflow
or armature (import contract of ``.importlinter``).
"""
# Importation des modules
# Modules de base
from __future__ import annotations

from typing import Optional, Sequence

import numpy as np


# Modèle naïf saisonnier
class SeasonalNaiveForecaster:
    """Forecast each future period by the value observed one season earlier.

    With ``drift``, the mean seasonal change of the history is added once per
    season ahead, so that a trending series is extended rather than repeated.

    Args:
        season_length: Number of periods of a season (4 for quarterly series,
            12 for monthly ones, 1 for a plain naive forecast).
        drift: Whether to extend the mean seasonal change.

    Attributes:
        history_: Observations seen by :meth:`fit`.
        drift_: Mean seasonal change added per season ahead (0 without drift).

    Raises:
        ValueError: If ``season_length`` is not positive.

    Examples:
        >>> model = SeasonalNaiveForecaster(season_length=2).fit([1.0, 2.0, 3.0, 4.0])
        >>> model.predict(3).tolist()
        [3.0, 4.0, 3.0]
        >>> SeasonalNaiveForecaster(season_length=2, drift=True).fit([1.0, 2.0, 3.0, 4.0]).predict(3).tolist()
        [5.0, 6.0, 7.0]
    """

    def __init__(self, season_length: int = 1, drift: bool = False) -> None:
        # Vérification des arguments
        if season_length < 1:
            raise ValueError(f"season_length must be positive, got {season_length}")
        self.season_length = season_length
        self.drift = drift

    # Apprentissage : mémorisation de l'historique et de la dérive saisonnière
    def fit(self, y: Sequence[float]) -> "SeasonalNaiveForecaster":
        """Store the history of the series.

        Args:
            y: Observations, oldest first, without missing values.

        Returns:
            The fitted model.

        Raises:
            ValueError: If the history is shorter than one season.
        """
        history = np.asarray(y, dtype=float)
        if history.size < self.season_length:
            raise ValueError(
                f"history of {history.size} periods is shorter than one season ({self.season_length})"
            )
        self.history_ = history
        # Dérive : variation saisonnière moyenne, nulle sans saison complète précédente
        changes = history[self.season_length:] - history[:-self.season_length]
        self.drift_ = float(changes.mean()) if self.drift and changes.size else 0.0
        return self

    # Prévision des périodes suivantes
    def predict(self, horizon: int) -> np.ndarray:
        """Forecast the next ``horizon`` periods.

        Args:
            horizon: Number of periods ahead.

        Returns:
            The forecasts, one per period ahead.

        Raises:
            ValueError: If the model is not fitted or ``horizon`` is not positive.
        """
        if not hasattr(self, "history_"):
            raise ValueError("the model is not fitted")
        if horizon < 1:
            raise ValueError(f"horizon must be positive, got {horizon}")
        steps = np.arange(horizon)
        last_season = self.history_[-self.season_length:]
        # Période de la dernière saison observée, puis nombre de saisons d'avance
        repeated = last_season[steps % self.season_length]
        seasons_ahead = steps // self.season_length + 1
        return repeated + self.drift_ * seasons_ahead


# Erreur absolue moyenne
def mean_absolute_error(y_true: Sequence[float], y_pred: Sequence[float]) -> float:
    """Return the mean absolute error of forecasts.

    Args:
        y_true: Observed values.
        y_pred: Forecasts of the same periods.

    Returns:
        The mean of the absolute errors.

    Examples:
        >>> mean_absolute_error([1.0, 2.0], [2.0, 2.0])
        0.5
    """
    return float(np.mean(np.abs(np.asarray(y_true, dtype=float) - np.asarray(y_pred, dtype=float))))


# Erreur absolue moyenne rapportée à celle du modèle naïf saisonnier en échantillon
def mean_absolute_scaled_error(
    y_true: Sequence[float],
    y_pred: Sequence[float],
    y_train: Sequence[float],
    season_length: int = 1,
) -> Optional[float]:
    """Return the mean absolute scaled error (MASE) of forecasts.

    The error is divided by the in-sample mean absolute error of the seasonal
    naive forecast, so that series of different scales compare: below 1, the
    forecasts beat the naive benchmark on the training history.

    Args:
        y_true: Observed values of the evaluated periods.
        y_pred: Forecasts of the same periods.
        y_train: Training history, oldest first.
        season_length: Number of periods of a season.

    Returns:
        The MASE, or ``None`` when the history is constant (no scale).

    Examples:
        >>> mean_absolute_scaled_error([3.0], [2.0], [1.0, 2.0], season_length=1)
        1.0
    """
    train = np.asarray(y_train, dtype=float)
    scale = float(np.mean(np.abs(train[season_length:] - train[:-season_length]))) if train.size > season_length else 0.0
    if scale == 0.0:
        return None
    return mean_absolute_error(y_true, y_pred) / scale
