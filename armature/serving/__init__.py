"""Serving layer: DuckLake tables and datasets published atomically for their readers.

:class:`ServingCatalog` attaches the serving catalog and its read-only sources
and publishes every flat table and every dataset at the data contract of a
publication in one transaction (:mod:`armature.serving.dataset`).
"""
# Importation des éléments d'intérêt du sous-module
from .catalog import (
    MODES,
    ServingCatalog,
    ServingPublicationError,
    ServingTableSpec,
    TableStats,
)
from .dataset import (
    DatasetColumn,
    DatasetContractError,
    DatasetSpec,
    DatasetStats,
    build_dataset_specs,
    dataset_declaration_errors,
)

# Réexport des éléments d'intérêt du sous-module
__all__ = [
    "MODES",
    "DatasetColumn",
    "DatasetContractError",
    "DatasetSpec",
    "DatasetStats",
    "ServingCatalog",
    "ServingPublicationError",
    "ServingTableSpec",
    "TableStats",
    "build_dataset_specs",
    "dataset_declaration_errors",
]
