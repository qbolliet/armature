"""Cursors seen as entries of a freshness registry: unit, fields, invalidation.

A step that reads its upstream incrementally records how far it read: its
**cursor**. The reading itself depends on the storage of the upstream (the
snapshots of a DuckLake catalog, see :mod:`armature.ducklake.cursors`), but
what is recorded is an ordinary registry entry, which can be invalidated
without any access to the storage.
"""
# Importation des modules
from __future__ import annotations
# Modules de base
from dataclasses import replace
from typing import Iterable, List, Optional

# Modules du package
from armature.freshness.registry import FreshnessRegistry, Unit

# Champ d'une entrée portant l'empreinte de ce que l'étape lit
FINGERPRINT_FIELD = "fingerprint"
# Empreinte enregistrée par une invalidation (jamais égale à une empreinte calculée)
INVALIDATED = "invalidated"


# Fonction de construction de l'unité d'un curseur
def cursor_unit(step: str, catalog: str, schema: str) -> Unit:
    """Return the registry unit of the cursor of a step on an upstream table.

    Args:
        step: Step reading the table.
        catalog: Catalog of the table.
        schema: Schema of the table.

    Returns:
        The unit.

    Examples:
        >>> cursor_unit("scores", "sales", "orders").key
        'scores|sales|orders'
    """
    return Unit.of(step=step, catalog=catalog, schema=schema)


# Fonction d'invalidation des curseurs d'une étape
def invalidate_cursors(
    registry: FreshnessRegistry, step: str, schemas: Optional[Iterable[str]] = None
) -> List[Unit]:
    """Invalidate the cursors of a step: its next run re-reads its whole upstream.

    The position of the cursor is kept (the maintenance keeps honouring it),
    only its fingerprint is replaced by a value no read ever computes.

    Args:
        registry: Registry of the cursors of every step.
        step: Step whose cursors are invalidated.
        schemas: Schemas whose cursor is invalidated; ``None`` for all.

    Returns:
        The cursors invalidated, sorted (in memory until the registry is saved).

    Examples:
        >>> from armature.freshness.registry import RegistryEntry, _EmptyLoader
        >>> registry = FreshnessRegistry("scores.json", None, "cursors",
        ...                              shard_of=lambda u: u.get("step"), loader=_EmptyLoader())
        >>> unit = cursor_unit("scores", "sales", "orders")
        >>> registry.upsert(RegistryEntry(unit, extra={"snapshot": 3, "fingerprint": "ab"}))
        >>> [u.key for u in invalidate_cursors(registry, "scores")], registry.get(unit).extra
        (['scores|sales|orders'], {'snapshot': 3, 'fingerprint': 'invalidated'})
    """
    wanted = set(schemas) if schemas is not None else None
    invalidated: List[Unit] = []
    for entry in list(registry.iter_entries()):
        if entry.unit.get("step") != step:
            continue
        if wanted is not None and entry.unit.get("schema") not in wanted:
            continue
        registry.upsert(replace(entry, extra={**entry.extra, FINGERPRINT_FIELD: INVALIDATED}))
        invalidated.append(entry.unit)
    return sorted(invalidated)
