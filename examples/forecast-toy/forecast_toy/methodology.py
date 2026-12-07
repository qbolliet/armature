"""Methodology lock of the project.

``LOCK`` ties each methodological name to the fingerprint of its code
(``methodology.lock``, next to this module, written by ``kedro
forecast methodology lock``). The revision of a name enters the
fingerprints of the freshness registries once positive: a ``--bump`` makes
every unit computed with the name stale.
"""
# Importation des modules
# Modules de base
from pathlib import Path

# Socle
from armature.methodology import MethodologyLock

# Modules du package
from forecast_toy.methodology_sources import METHODOLOGY_SOURCES

# Nom méthodologique du modèle de prévision
NAIVE_FORECAST = "naive_forecast"

LOCK = MethodologyLock(
    path=Path(__file__).with_name("methodology.lock"),
    sources=METHODOLOGY_SOURCES,
    command="kedro forecast methodology",
)
