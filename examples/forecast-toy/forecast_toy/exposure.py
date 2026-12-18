"""Catalogs of the project exposed to the read API of a platform.

The serving catalog holds datasets at the data contract (``serving.DATASETS``):
self-described schemas that the shared read API of a platform serves without
knowing the project. ``kedro forecast api-fragment`` writes, from the
parameters, the block of ``deploy/platform/project.yaml`` that declares the
catalog to the platform; the API reads it with the read-only role.
"""
# Importation des modules
# Modules de base
from typing import Any, List, Mapping

# Socle
from armature.deploy.platform import ApiCatalog, ApiExposure

# Secret du rôle de lecture seule, tenu par l'opérateur PostgreSQL de la plateforme
READER_SECRET = "forecast-toy-reader-password"


# Catalogues exposés
def api_catalogs(parameters: Mapping[str, Any]) -> List[ApiCatalog]:
    """Return the exposed catalogs: the serving catalog and its datasets.

    Args:
        parameters: Project parameters of the deployed environment.

    Returns:
        One catalog named like its database, limited to the declared datasets.

    Examples:
        >>> serving = {"LOCATION": {"dbname": "p_serving", "data_path": "p/datasets/serving/"},
        ...            "DATASETS": {"scores": {}}}
        >>> api_catalogs({"serving": serving})[0].schemas
        ('scores',)
    """
    serving = parameters["serving"]
    location = serving["LOCATION"]
    return [ApiCatalog(
        name=location["dbname"],
        database=location["dbname"],
        data_path=location["data_path"],
        schemas=tuple(serving.get("DATASETS") or ()),
        secret=READER_SECRET,
    )]


# Exposition déclarée aux commandes du projet
EXPOSURE = ApiExposure(api_catalogs)
