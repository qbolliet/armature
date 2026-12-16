"""Kedro dataset of the API clients of the download steps (extra ``downloads``).

The module is apart from the other datasets because it is the only one that
needs ``statflows``: a project that stores its tables in DuckLake without
downloading anything imports :mod:`armature.kedro.datasets` without it.
"""
# Importation des modules
# Modules de base
from typing import Any, Dict, Mapping, Optional

# Kedro
from kedro.io import AbstractDataset, DatasetError

# Modules internes
from armature.extras import requires_extra

# Fabrique de clients (acquisition des données brutes)
with requires_extra("downloads"):
    from statflows import ClientFactory


# Dataset d'une fabrique de client d'API
class ClientFactoryDataset(AbstractDataset[ClientFactory, None]):
    """Read-only dataset handing out the factory of one API client.

    Args:
        factory: Provider alias known to :class:`statflows.ClientFactory`
            (``"oecd"``…) or dotted path of the client class (a network-free
            class in an isolated test environment).
        options: Public keyword arguments of the client.
        credentials: Secret keyword arguments (an API key entry of
            ``credentials.yml``); empty values are dropped, the client then
            applying its own default.
        metadata: Free metadata, ignored by Kedro.

    Examples:
        >>> dataset = ClientFactoryDataset(factory="collections.OrderedDict",
        ...     options={"a": 1}, credentials={"key": ""})
        >>> dataset.load()()
        OrderedDict({'a': 1})
    """

    def __init__(
        self,
        *,
        factory: str,
        options: Optional[Mapping[str, Any]] = None,
        credentials: Optional[Mapping[str, Any]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        self._path = str(factory)
        # Valeurs secrètes vides (variable d'environnement absente) écartées
        self._secrets = {key: value for key, value in (credentials or {}).items() if value not in ("", None)}
        self._options = dict(options or {})
        self._public = sorted(self._options)
        self.metadata = metadata

    def load(self) -> ClientFactory:
        """Return the client factory (no client built here).

        Raises:
            TypeError: If the client does not accept an option or a credential.
            ValueError: If an option is not a valid enum value of the client.
        """
        # Secrets passés en credentials : masqués par le repr de la fabrique
        return ClientFactory(self._path, options=self._options, credentials=self._secrets)

    def save(self, data: Any) -> None:
        """Refuse any write: the factory is an input only.

        Raises:
            DatasetError: Always.
        """
        raise DatasetError("ClientFactoryDataset is read-only")

    def _describe(self) -> Dict[str, Any]:
        """Describe the dataset (class path and public option names, never secrets)."""
        return {"factory": self._path, "options": self._public}
