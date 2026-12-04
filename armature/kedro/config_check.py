"""Consistency checks between the Kedro catalog and what the project expects of it.

The catalog of a project repeats locations its steps read in the parameters
(catalog database and alias, schema, bucket, data path, registry template):
the duplication keeps the catalog readable in kedro-viz, and these checks keep
the two in step. The project derives, from its parameters alone, what every
dataset must designate (a mapping ``dataset name -> expectation``);
:func:`catalog_mismatches` compares it to the datasets of an instantiated
catalog, without opening any connection. Used by the ``config-check`` command
of the project (see :func:`armature.kedro.cli.make_cli`) and by its tests.

What a dataset designates (:func:`designated`):

* :class:`~armature.kedro.datasets.DuckLakeTableDataset` — its
  :class:`~armature.ducklake.DuckLakeLocation`;
* :class:`~armature.kedro.datasets.FreshnessRegistryDataset` — an
  :class:`ExpectedRegistry`;
* :class:`~armature.kedro.datasets.ServingCatalogDataset` — an
  :class:`ExpectedServing`;
* any other dataset exposing a ``designation()`` method (a dataset of the
  project) — the value it returns;
* otherwise, the name of its class.
"""
# Importation des modules
# Modules de base
from dataclasses import dataclass, field
from typing import Any, List, Mapping, Optional

# Modules internes
from armature.ducklake import DuckLakeLocation


# Attendu d'un registre de fraîcheur
@dataclass(frozen=True)
class ExpectedRegistry:
    """What a freshness-registry dataset must designate.

    Attributes:
        path_template: Fragment path template.
        bucket: S3 bucket of the fragments.
        step: Step name recorded in the fragments.
    """

    path_template: str
    bucket: Optional[str]
    step: str


# Attendu du catalogue de restitution
@dataclass(frozen=True)
class ExpectedServing:
    """What the serving-catalog dataset must designate.

    Attributes:
        location: The serving catalog and schema.
        sources: Source catalogs attached read-only, by alias.
    """

    location: DuckLakeLocation
    sources: Mapping[str, DuckLakeLocation] = field(default_factory=dict)


# Fonction de lecture de ce que désigne un dataset instancié
def designated(dataset: Any) -> Any:
    """Return what a dataset designates, in the form of the expectations.

    Args:
        dataset: Dataset of an instantiated catalog.

    Returns:
        The designation (see the module documentation); nothing is read nor
        connected.

    Examples:
        >>> from armature.kedro.datasets import FreshnessRegistryDataset
        >>> designated(FreshnessRegistryDataset(path_template="state/{edition}.json", step="fit"))
        ExpectedRegistry(path_template='state/{edition}.json', bucket=None, step='fit')
    """
    from armature.kedro.datasets import (
        DuckLakeTableDataset,
        FreshnessRegistryDataset,
        ServingCatalogDataset,
    )

    if isinstance(dataset, DuckLakeTableDataset):
        return dataset.location
    if isinstance(dataset, FreshnessRegistryDataset):
        registry = dataset.load()
        return ExpectedRegistry(registry.path_template, registry.bucket, registry.step)
    if isinstance(dataset, ServingCatalogDataset):
        catalog = dataset.load()
        return ExpectedServing(catalog.location, dict(catalog.sources))
    # Dataset propre au projet : il décrit lui-même ce qu'il désigne
    designation = getattr(dataset, "designation", None)
    if callable(designation):
        return designation()
    return type(dataset).__name__


# Fonction de comparaison du catalogue et des attendus du projet
def catalog_mismatches(catalog: Any, expected: Mapping[str, Any]) -> List[str]:
    """List the differences between the catalog and what the project expects.

    Every expected dataset is fetched from the catalog (factories resolved by
    name) and compared to its expectation. No connection is opened.

    Args:
        catalog: Instantiated Kedro ``DataCatalog`` (``context.catalog``).
        expected: Mapping ``dataset name -> expectation`` derived by the
            project from the parameters of the same environment.

    Returns:
        One readable message per difference (empty when consistent).

    Examples:
        >>> from kedro.io import DataCatalog
        >>> catalog_mismatches(DataCatalog(), {"state.fit": None})
        ['state.fit: missing from the catalog']
    """
    messages: List[str] = []
    for name, expectation in sorted(expected.items()):
        try:
            dataset = catalog.get(name)
        except Exception as exc:  # dataset inconnu ou invalide
            messages.append(f"{name}: not resolvable from the catalog ({exc})")
            continue
        if dataset is None:
            messages.append(f"{name}: missing from the catalog")
            continue
        designation = designated(dataset)
        if designation != expectation:
            messages.append(f"{name}: catalog designates {designation}, parameters expect {expectation}")
    return messages
