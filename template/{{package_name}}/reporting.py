"""Layout of the run reports of the project steps.

The report of a run (MLflow description and HTML artifact) opens with the key
figures of its step; the registry below gives them, by step name.
"""
# Importation des modules
# Modules de base
from typing import List, Mapping

# Socle
from armature.tracking.sections import SectionsRegistry


# Chiffres clés de l'étape de prévision
def forecast_figures(metrics: Mapping[str, float]) -> List[str]:
    """Return the key figures of the forecasting step.

    Args:
        metrics: Metrics of the step.

    Returns:
        One sentence per figure.

    Examples:
        >>> forecast_figures({"forecasts/units/n_written": 3.0, "forecasts/holdout/mase_mean": 0.8})
        ['3 séries prévues', 'MASE moyen sur l’échantillon retenu : 0.80']
    """
    figures = [f"{int(metrics.get('forecasts/units/n_written', 0))} séries prévues"]
    if "forecasts/holdout/mase_mean" in metrics:
        figures.append(f"MASE moyen sur l’échantillon retenu : {metrics['forecasts/holdout/mase_mean']:.2f}")
    return figures


# Registre des sections du rapport, par étape
SECTIONS = SectionsRegistry({"forecasts": (forecast_figures, None)})
