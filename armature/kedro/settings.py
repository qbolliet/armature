"""Kedro settings of a project built on :mod:`armature`.

:func:`project_settings` returns every value the ``settings.py`` of a Kedro
project declares, built from the identity of the project (its namespace, the
environment variable of its isolated test root, its scope filters of a
one-off forcing). The invariants of the production skeleton are guaranteed
here rather than repeated in each project:

* the parameters of an environment are merged "softly" into the base ones (an
  environment only overrides a few keys of a block: recursive merge of the
  mappings, lists replaced);
* Kedro reserves ``oc.env`` to the credentials, so that no secret reaches the
  parameters; two resolvers only read the environment elsewhere:
  ``<namespace>.env`` (description of the MLflow tracking set in the pods by
  the Argo rendering) and ``<namespace>.test_root`` (temporary root of an
  isolated test environment);
* the configuration patterns ``argo`` (validated by argo-kedro, ``workflow``
  block read by the rendering) and ``mlflow`` (kedro-mlflow) are declared;
* the run hooks are registered **before** the guarded MLflow hook: pluggy
  calls the hook registered last first, so the MLflow run of the task is
  opened before :class:`~armature.kedro.hooks.RunHooks` tags it (its
  ``before_pipeline_run`` is moreover declared ``trylast``);
* the hook of the kedro-mlflow plugin is disabled, replaced by
  :class:`~armature.kedro.mlflow_hook.GuardedMlflowHook` (same behaviour, but
  no tracking error ever stops a computation). The hook of argo-kedro stays
  active: it validates ``argo.yml`` and exposes it as ``context.argo``.
"""
# Importation des modules
# Modules de base
from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple, Type

# Kedro
from kedro.config import OmegaConfigLoader

# Modules du package
from armature.freshness import ScopeFilter
from armature.kedro.config import EnvironmentRootResolver, resolve_tracking_env
from armature.kedro.hooks import RunHooks
from armature.kedro.mlflow_hook import GuardedMlflowHook

# Motifs des sections de configuration lues par le socle (argo-kedro, kedro-mlflow)
CONFIG_PATTERNS: Mapping[str, Tuple[str, ...]] = {
    "argo": ("argo*", "argo*/**"),
    "mlflow": ("mlflow*", "mlflow*/**"),
}
# Plugins dont le hook est désactivé (nom de distribution tel que déclaré dans ses
# métadonnées) : kedro-mlflow, remplacé par le hook MLflow gardé
DISABLED_PLUGIN_HOOKS: Tuple[str, ...] = ("kedro_mlflow",)
# Suffixes des résolveurs de configuration du projet (`<namespace>.<suffixe>`)
TRACKING_RESOLVER = "env"
TEST_ROOT_RESOLVER = "test_root"


# Réglages Kedro d'un projet
@dataclass(frozen=True)
class ProjectSettings:
    """Values of the ``settings.py`` of a Kedro project.

    Attributes:
        namespace: Namespace of the project (configuration resolvers, group of
            the project commands).
        conf_source: Configuration folder (``CONF_SOURCE``).
        config_loader_class: Configuration loader (``CONFIG_LOADER_CLASS``).
        config_loader_args: Arguments of the loader (``CONFIG_LOADER_ARGS``).
        hooks: Project hooks, in registration order (``HOOKS``).
        disable_hooks_for_plugins: Plugins whose hook is disabled
            (``DISABLE_HOOKS_FOR_PLUGINS``).
    """

    namespace: str
    conf_source: str
    config_loader_class: Type[Any]
    config_loader_args: Dict[str, Any] = field(default_factory=dict)
    hooks: Tuple[Any, ...] = ()
    disable_hooks_for_plugins: Tuple[str, ...] = ()


# Fonction de construction des réglages d'un projet
def project_settings(
    namespace: str,
    *,
    test_root_env: str,
    scope_filters: Sequence[ScopeFilter] = (),
    extra_config_patterns: Optional[Mapping[str, Sequence[str]]] = None,
    conf_source: str = "conf",
    base_env: str = "base",
    default_run_env: str = "local",
) -> ProjectSettings:
    """Build the Kedro settings of a project.

    Args:
        namespace: Namespace of the project: prefix of its configuration
            resolvers (``${<namespace>.env:…}``, ``${<namespace>.test_root:…}``)
            and group of its commands (``kedro <namespace> …``).
        test_root_env: Environment variable naming the temporary root of the
            isolated test environment, read by ``<namespace>.test_root``.
        scope_filters: Scope filters of a one-off forcing, described in the
            ``forced`` tag of the MLflow runs.
        extra_config_patterns: Configuration patterns of the project, added to
            those of the skeleton (``argo``, ``mlflow``).
        conf_source: Configuration folder, relative to the project root.
        base_env: Base environment of the configuration.
        default_run_env: Environment loaded when neither ``--env`` nor
            ``KEDRO_ENV`` names one.

    Returns:
        The settings; ``settings.py`` assigns each attribute to the Kedro name.

    Raises:
        ValueError: If an extra configuration pattern redefines one of the skeleton.

    Examples:
        >>> settings = project_settings("example", test_root_env="EXAMPLE_TEST_ROOT")
        >>> sorted(settings.config_loader_args["custom_resolvers"])
        ['example.env', 'example.test_root']
        >>> [type(hook).__name__ for hook in settings.hooks]
        ['RunHooks', 'GuardedMlflowHook']
    """
    # Vérification des motifs du projet : ceux du socle ne sont jamais redéfinis
    extra = dict(extra_config_patterns or {})
    redefined = sorted(set(extra) & set(CONFIG_PATTERNS))
    if redefined:
        raise ValueError(f"Configuration patterns {redefined} are declared by armature")
    patterns = {name: list(globs) for name, globs in {**CONFIG_PATTERNS, **extra}.items()}
    loader_args: Dict[str, Any] = {
        "base_env": base_env,
        "default_run_env": default_run_env,
        "merge_strategy": {"parameters": "soft"},
        "custom_resolvers": {
            f"{namespace}.{TRACKING_RESOLVER}": resolve_tracking_env,
            f"{namespace}.{TEST_ROOT_RESOLVER}": EnvironmentRootResolver(test_root_env),
        },
        "config_patterns": patterns,
    }
    # Ordre significatif des hooks : celui du suivi MLflow est appelé le premier
    hooks = (RunHooks(scope_filters=scope_filters), GuardedMlflowHook())
    return ProjectSettings(
        namespace=namespace,
        conf_source=conf_source,
        config_loader_class=OmegaConfigLoader,
        config_loader_args=loader_args,
        hooks=hooks,
        disable_hooks_for_plugins=DISABLED_PLUGIN_HOOKS,
    )
