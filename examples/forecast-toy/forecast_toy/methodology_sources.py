"""Code covered by the methodology lock, by methodological name.

Each name lists importable sources (``package.module`` or
``package.module::Object``) whose code defines it. Changing this code changes
the fingerprint recorded in ``methodology.lock``: ``kedro forecast
methodology check`` then fails until the change is declared, by ``lock --bump
NAME`` (the results change: every unit of the name is recomputed) or ``lock
--accept NAME`` (refactoring without effect on the results).
"""
# Importation des modules
# Modules de base
from typing import Mapping, Tuple

# Sources de chaque nom méthodologique
METHODOLOGY_SOURCES: Mapping[str, Tuple[str, ...]] = {
    "naive_forecast": ("forecast_toy.models.naive",),
}
