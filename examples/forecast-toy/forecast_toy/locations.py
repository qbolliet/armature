"""Locations of the project data, read from the parameters only.

The parameters are the single description of where each table and registry
lives; the nodes build their handles from them, and ``kedro forecast
config-check`` verifies that the catalog designates the same places.
"""
# Importation des modules
# Modules de base
from typing import Any, Dict, Mapping

# Socle
from armature.ducklake import DuckLakeLocation


# Emplacement DuckLake d'un bloc de paramètres
def location(block: Mapping[str, Any]) -> DuckLakeLocation:
    """Return the DuckLake location of a parameter block (its ``LOCATION`` key).

    Args:
        block: Parameter block (``series``, ``forecasts``, ``serving``).

    Returns:
        The location.

    Examples:
        >>> location({"LOCATION": {"dbname": "d", "catalog_alias": "d", "schema": "s",
        ...                        "bucket": None, "data_path": "p/"}}).schema
        's'
    """
    return DuckLakeLocation(**block["LOCATION"])


# Catalogues sources de la publication de service
def serving_sources(parameters: Mapping[str, Any]) -> Dict[str, DuckLakeLocation]:
    """Return the source catalogs attached read-only to the serving catalog.

    Args:
        parameters: Project parameters.

    Returns:
        Catalog alias → location, for the observations and the forecasts.
    """
    sources = [location(parameters["series"]), location(parameters["forecasts"])]
    return {source.catalog_alias: source for source in sources}
