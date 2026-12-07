"""Tests of the methodology: the seasonal naive model and its accuracy measures."""
# Importation des modules
import numpy as np
import pytest

from forecast_toy.models.naive import (
    SeasonalNaiveForecaster,
    mean_absolute_error,
    mean_absolute_scaled_error,
)


def test_a_seasonal_pattern_is_repeated() -> None:
    history = [1.0, 5.0, 2.0, 8.0] * 3
    forecast = SeasonalNaiveForecaster(season_length=4).fit(history).predict(6)
    assert forecast.tolist() == [1.0, 5.0, 2.0, 8.0, 1.0, 5.0]


def test_the_drift_extends_a_trend_once_per_season() -> None:
    history = np.arange(8, dtype=float)
    forecast = SeasonalNaiveForecaster(season_length=4, drift=True).fit(history).predict(5)
    # Variation saisonnière moyenne : +4 par saison
    assert forecast.tolist() == [8.0, 9.0, 10.0, 11.0, 12.0]


def test_a_history_shorter_than_one_season_is_refused() -> None:
    with pytest.raises(ValueError, match="shorter than one season"):
        SeasonalNaiveForecaster(season_length=4).fit([1.0, 2.0])


def test_an_unfitted_model_does_not_forecast() -> None:
    with pytest.raises(ValueError, match="not fitted"):
        SeasonalNaiveForecaster().predict(1)


def test_accuracy_measures() -> None:
    assert mean_absolute_error([1.0, 3.0], [2.0, 2.0]) == 1.0
    # Référence naïve en échantillon : erreur moyenne de 2 sur l'historique
    assert mean_absolute_scaled_error([5.0], [4.0], [0.0, 2.0, 4.0]) == 0.5
    assert mean_absolute_scaled_error([1.0], [1.0], [3.0, 3.0, 3.0]) is None
