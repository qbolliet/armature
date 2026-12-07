"""Freshness registries ``kedro forecast invalidate-freshness`` may reset.

An invalidation marks units stale without waiting for a forcing: the next
scheduled run recomputes them. Example: ``kedro forecast
invalidate-freshness --step forecasts --series S01 --dry-run``.
"""
# Importation des modules
# Socle
from armature.kedro.invalidation import InvalidableStep, Invalidation

# Modules du package
from forecast_toy.freshness_scope import SCOPE_FILTERS

INVALIDATION = Invalidation(
    steps=(
        InvalidableStep("series", frozenset({"series"})),
        InvalidableStep("forecasts", frozenset({"series"})),
    ),
    scope_filters=SCOPE_FILTERS,
)
