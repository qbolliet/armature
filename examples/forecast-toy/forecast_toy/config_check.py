"""Datasets ``kedro forecast config-check`` compares with the parameters.

The catalog and the parameters both describe where the data lives: the
catalog for Kedro, the parameters for the nodes. This module states, from the
parameters, what each dataset must designate; the command fails on any
difference, before anything is deployed.
"""
# Importation des modules
# Modules de base
from typing import Any, Dict, Mapping

# Socle
from armature.kedro.config_check import ExpectedRegistry, ExpectedServing

# Modules du package
from forecast_toy.locations import location, serving_sources


# Fonction des datasets attendus
def expected_datasets(parameters: Mapping[str, Any]) -> Dict[str, Any]:
    """Return what each dataset of the catalog must designate.

    Args:
        parameters: Project parameters of the checked environment.

    Returns:
        Dataset name → expected designation (DuckLake location, registry,
        serving catalog).
    """
    series, forecasts, serving = parameters["series"], parameters["forecasts"], parameters["serving"]
    expected: Dict[str, Any] = {
        "series.observations": location(series),
        "forecasts.table": location(forecasts),
        "state.forecasts": ExpectedRegistry(
            forecasts["REGISTRY"]["PATH_TEMPLATE"], forecasts["REGISTRY"]["BUCKET"], "forecasts"
        ),
        "serving.tables": ExpectedServing(location(serving), serving_sources(parameters)),
    }
    expected["state.series"] = ExpectedRegistry(
        series["REGISTRY"]["PATH_TEMPLATE"], series["REGISTRY"]["BUCKET"], "series"
    )
    return expected
