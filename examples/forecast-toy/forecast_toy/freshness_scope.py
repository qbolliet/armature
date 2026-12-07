"""Scope of a one-off forcing of the project.

A forcing (``runtime.FORCE_STEPS``) recomputes every unit of the forced steps;
a scope filter narrows it to some units. Here the units are series: the key
``runtime.FORCE_SCOPE.SERIES`` (``S01,S02``) restricts the forcing to these
series, and the ``--series`` option of ``invalidate-freshness`` does the same
for an invalidation.
"""
# Importation des modules
# Modules de base
from typing import Tuple

# Socle
from armature.freshness import ScopeFilter

# Filtres du périmètre : nom (clé `FORCE_SCOPE.<NOM>`, option de commande) et dimensions
SCOPE_FILTERS: Tuple[ScopeFilter, ...] = (ScopeFilter("series", ("series",)),)
