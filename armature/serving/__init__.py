"""Serving layer: DuckLake tables published atomically for the dashboards.

:class:`ServingCatalog` attaches the serving catalog and its read-only sources
and publishes every table of a publication in one transaction.
"""
# Importation des éléments d'intérêt du sous-module
from .catalog import (
    MODES,
    ServingCatalog,
    ServingPublicationError,
    ServingTableSpec,
    TableStats,
)

# Réexport des éléments d'intérêt du sous-module
__all__ = [
    "MODES",
    "ServingCatalog",
    "ServingPublicationError",
    "ServingTableSpec",
    "TableStats",
]
