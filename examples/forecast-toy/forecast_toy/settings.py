"""Kedro settings of the project, built by armature.

``project_settings`` guarantees the invariants shared by every project built
on armature: the ``forecast.env`` and ``forecast.test_root``
resolvers of the configuration, the "soft" merge of the parameters (an
environment overrides keys of ``base`` without replacing whole blocks), the run
hooks then the guarded MLflow hook (tracking never blocks a run), and the
native hook of kedro-mlflow disabled.
"""
# Importation des modules
# Socle
from armature.kedro.settings import project_settings

# Modules du package
from forecast_toy.freshness_scope import SCOPE_FILTERS

_SETTINGS = project_settings(
    "forecast",
    # Racine de l'environnement `test` : catalogues, registres et MLflow sous ce dossier
    test_root_env="FORECAST_TOY_TEST_ROOT",
    # Périmètre du forçage, enregistré en tag `forced` des runs MLflow
    scope_filters=SCOPE_FILTERS,
    conf_source="config",
)
CONF_SOURCE = _SETTINGS.conf_source
CONFIG_LOADER_CLASS = _SETTINGS.config_loader_class
CONFIG_LOADER_ARGS = _SETTINGS.config_loader_args
HOOKS = _SETTINGS.hooks
DISABLE_HOOKS_FOR_PLUGINS = _SETTINGS.disable_hooks_for_plugins
