"""Registres de fraîcheur témoins, communs au jeu de fichiers de référence et à ses tests.

Les fichiers de ``tests/golden/registries/`` ont été écrits par armature 0.2.0, dont les
registres passaient par le stockage JSON de ``statflows`` 0.4.1. Ils figent le format en
production : un registre relu puis réécrit par le code courant doit redonner le même texte,
aux mêmes chemins. Ils ne se régénèrent donc pas avec le code courant.
"""

from __future__ import annotations

from typing import Any, Optional

from armature.freshness import FreshnessRegistry, RegistryEntry, Unit, parse_instant

# Gabarit à deux champs : un dossier par édition, un fragment par région
TEMPLATE = "project/state/scores/{edition}/{region}.json"
# Gabarit des curseurs : un fragment par étape, plusieurs unités par fragment
CURSORS_TEMPLATE = "project/state/cursors/{step}.json"


def scores_registry(bucket: Optional[str], prefix: str = "", **storage: Any) -> FreshnessRegistry:
    """Registre à fragments, rempli d'entrées couvrant chaque champ du format."""
    registry = FreshnessRegistry(
        prefix + TEMPLATE, bucket, "scores", lambda u: f"{u.get('edition')}/{u.get('region')}", **storage
    )
    # Entrée complète, champs propres à l'étape et caractères non ASCII
    registry.upsert(RegistryEntry(
        Unit.of(edition="E2017", region="région-nord"),
        parse_instant("2026-01-02T03:04:05.678901+00:00"),
        upstream_watermark=parse_instant("2025-12-31T23:59:59+00:00"),
        fingerprints={"z/inbound": "0123456789abcdef", "a": "fedcba9876543210"},
        reason="new_data",
        extra={"n_rows": 12, "ratio": 0.1, "years_scope": [2017, 2018], "note": "éàü – “x”", "nested": {"b": None, "a": True}},
    ))
    # Passe commencée sans être terminée, changement amont en attente
    registry.upsert(RegistryEntry(Unit.of(edition="E2017", region="a b/c@d"), pending_since=42, reason="pending"))
    # Valeurs assainies en nom de fragment : point initial, valeur vide
    registry.upsert(RegistryEntry(Unit.of(edition="E2022", region=".hidden"), parse_instant("2026-02-01")))
    registry.upsert(RegistryEntry(Unit.of(edition="E2022", region=""), parse_instant("2026-02-01")))
    return registry


def cursors_registry(bucket: Optional[str], prefix: str = "", **storage: Any) -> FreshnessRegistry:
    """Registre de curseurs : deux unités dans un même fragment, dans le désordre."""
    registry = FreshnessRegistry(
        prefix + CURSORS_TEMPLATE, bucket, "cursors", lambda u: str(u.get("step")), **storage
    )
    for schema, snapshot in (("orders", 12), ("flows", 7)):
        registry.upsert(RegistryEntry(
            Unit.of(step="scores", catalog="sales", schema=schema), parse_instant("2026-03-01T00:00:00+00:00"),
            reason="absent", extra={"snapshot": snapshot, "fingerprint": "0011223344556677"},
        ))
    return registry
