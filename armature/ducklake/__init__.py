"""DuckLake access of the pipelines: locations, connectors, table handles.

The schema location and the credentials read from the environment live in
:mod:`armature.ducklake.location`, the connector factories and readers in
:mod:`armature.ducklake.connector`, the write handle of a fact table in
:mod:`armature.ducklake.table`. The cursors of the downstream steps
(:mod:`armature.ducklake.cursors`) and the low-level maintenance operations
(:mod:`armature.ducklake.maintenance`) are imported as submodules.
"""
# Importation des éléments d'intérêt du sous-module
# Emplacement d'un schéma et identifiants
from .location import (
    DuckLakeLocation,
    pg_credentials_from_env,
    s3_credentials_from_env,
)
# Fabriques de connecteurs et lecteurs de connexion
from .connector import (
    BorrowedReader,
    CheckedConnectorFactory,
    ConnectionReader,
    FileConnectorFactory,
    MissingCredentialsError,
    build_connector,
    connector_factory_for,
    require_credentials,
)
# Poignée d'écriture d'une table de faits et options d'écriture
from .table import (
    DuckLakeTable,
    attached_catalog_alias,
    compute_write_options,
    download_buffering_options,
    workflow_run_id,
)

# Réexport des éléments d'intérêt du sous-module
__all__ = [
    # Emplacement d'un schéma et identifiants
    "DuckLakeLocation",
    "pg_credentials_from_env",
    "s3_credentials_from_env",
    # Fabriques de connecteurs et lecteurs de connexion
    "BorrowedReader",
    "CheckedConnectorFactory",
    "ConnectionReader",
    "FileConnectorFactory",
    "MissingCredentialsError",
    "build_connector",
    "connector_factory_for",
    "require_credentials",
    # Poignée d'écriture d'une table de faits et options d'écriture
    "DuckLakeTable",
    "attached_catalog_alias",
    "compute_write_options",
    "download_buffering_options",
    "workflow_run_id",
]
