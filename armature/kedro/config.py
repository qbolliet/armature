"""Configuration of a Kedro project, loaded as a Kedro session would.

The code that runs outside a Kedro session (transitional scripts, command
line, renderer of the Argo DAG) reads the configuration with
:func:`load_parameters` and :func:`load_config_section`, which build the
``OmegaConfigLoader`` with the very arguments of the project settings
(``<package>.settings``: ``CONF_SOURCE``, ``CONFIG_LOADER_ARGS``), so that the
merge of the environments is the one of ``kedro run``.

The project is the package named by the caller, else the package Kedro was
configured with (``python -m <package>``, ``kedro …``), else the package
declared by the ``pyproject.toml`` (``[tool.kedro] package_name``) found from
the working directory. The environment is ``KEDRO_ENV``, else the default run
environment of the settings, as for ``kedro run``.

Two configuration resolvers are registered by the project settings (see
:func:`armature.kedro.settings.project_settings`): :func:`resolve_tracking_env`
reads the description of the MLflow tracking and the object storage set in the
pods, and
:class:`EnvironmentRootResolver` the temporary root of an isolated test
environment.
"""
# Importation des modules
# Modules de base
import copy
from dataclasses import dataclass
import functools
import importlib
import importlib.util
import os
from pathlib import Path
from types import ModuleType
from typing import Any, Dict, Mapping, Optional

# Modules du package
from armature.freshness.storage import S3_BUCKET_VARIABLE, S3_ENVIRONMENT

# Variable d'environnement de sélection de l'environnement Kedro (comme `kedro run`)
KEDRO_ENV_VARIABLE = "KEDRO_ENV"
# Fichier de description du projet Kedro et section qui nomme son paquet
_PYPROJECT = "pyproject.toml"


# Fonction de résolution du paquet du projet
def project_package(package: Optional[str] = None) -> str:
    """Return the Python package of the Kedro project.

    Args:
        package: Explicit package name; returned as is when given.

    Returns:
        ``package``, else the package Kedro was configured with
        (``kedro.framework.project.PACKAGE_NAME``), else the ``package_name``
        of the ``pyproject.toml`` of the Kedro project found from the working
        directory.

    Raises:
        RuntimeError: If no package is given, configured or declared.

    Examples:
        >>> project_package("my_project")
        'my_project'
    """
    if package:
        return package
    import kedro.framework.project as kedro_project

    # Paquet configuré par Kedro (`python -m <paquet>`, commande `kedro …`)
    if kedro_project.PACKAGE_NAME:
        return str(kedro_project.PACKAGE_NAME)

    # Paquet déclaré par le projet Kedro du répertoire courant
    from kedro.utils import find_kedro_project

    root = find_kedro_project(Path.cwd())
    if root is None:
        raise RuntimeError(
            "No Kedro project: no package given or configured, and no pyproject.toml with a "
            f"[tool.kedro] section from {Path.cwd()}"
        )
    import tomllib

    metadata = tomllib.loads((Path(root) / _PYPROJECT).read_text(encoding="utf-8"))
    return str(metadata["tool"]["kedro"]["package_name"])


# Fonction de lecture des réglages du projet
def project_settings_module(package: Optional[str] = None) -> ModuleType:
    """Return the settings module of the project (``<package>.settings``).

    Args:
        package: Project package (see :func:`project_package`).

    Returns:
        The imported module.

    Raises:
        ModuleNotFoundError: If the package has no settings module.
    """
    return importlib.import_module(f"{project_package(package)}.settings")


# Fonction de localisation de la racine du projet
@functools.lru_cache(maxsize=None)
def _project_root(package: str) -> Optional[Path]:
    """Return the Kedro project holding a package, ``None`` when installed elsewhere."""
    from kedro.utils import find_kedro_project

    spec = importlib.util.find_spec(package)
    if spec is None or spec.origin is None:
        return None
    root = find_kedro_project(Path(spec.origin).resolve().parent)
    return None if root is None else Path(root)


# Fonction de localisation de la racine du projet
def project_path(package: Optional[str] = None) -> Path:
    """Return the root directory of the Kedro project.

    Args:
        package: Project package (see :func:`project_package`).

    Returns:
        The directory holding the ``pyproject.toml`` of the project above the
        package (editable install, repository checkout), else the working
        directory (package installed outside its project).

    Examples:
        >>> project_path("no_such_package_anywhere") == Path.cwd()
        True
    """
    root = _project_root(project_package(package))
    return root if root is not None else Path.cwd()


# Résolveur de configuration de la racine d'un environnement isolé
@dataclass(frozen=True)
class EnvironmentRootResolver:
    """Configuration resolver of the root directory of an isolated environment.

    The project settings register it as ``<namespace>.test_root``
    (``${<namespace>.test_root:}`` or ``${<namespace>.test_root:state}``),
    used only by the files of an environment that writes every catalog,
    registry and work file under a temporary directory named by an
    environment variable. Only this variable is read, so the parameters
    still never receive a secret through the environment.

    Attributes:
        variable: Name of the environment variable holding the root directory.

    Examples:
        >>> resolve = EnvironmentRootResolver("EXAMPLE_TEST_ROOT")
        >>> resolve("state", {"EXAMPLE_TEST_ROOT": "/tmp/example"}).endswith("/tmp/example/state")
        True
    """

    variable: str

    def __call__(self, subpath: str = "", environ: Optional[Mapping[str, str]] = None) -> str:
        """Return the root directory, or a path below it.

        Args:
            subpath: Relative path appended to the root (``/``-separated).
            environ: Environment mapping; ``os.environ`` when ``None``.

        Returns:
            The absolute path, ``/``-separated, without trailing separator.

        Raises:
            KeyError: If the variable is unset or empty.
        """
        root = (os.environ if environ is None else environ).get(self.variable)
        if not root:
            raise KeyError(
                f"{self.variable} is not set: this environment writes every catalog and "
                "registry under this temporary directory"
            )
        base = Path(root).resolve().as_posix()
        return f"{base}/{subpath.strip('/')}" if subpath else base


# Variables d'environnement lisibles hors des credentials : description du suivi MLflow
# posée dans les pods par le rendu Argo (aucune n'est un secret ; les identifiants du
# serveur restent dans les credentials)
TRACKING_ENV_VARIABLES = frozenset({"MLFLOW_TRACKING_URI", "MLFLOW_EXPERIMENT_NAME", "WORKFLOW_ID"})
# Stockage objet posé au déploiement : bucket et point d'accès, ni l'un ni l'autre secret.
# Une même image se déploie ainsi sur n'importe quelle instance
STORAGE_ENV_VARIABLES = frozenset({S3_BUCKET_VARIABLE, S3_ENVIRONMENT["endpoint_url"]})
# Ensemble des variables lisibles par le résolveur `<namespace>.env`
READABLE_ENV_VARIABLES = TRACKING_ENV_VARIABLES | STORAGE_ENV_VARIABLES


# Résolveur de configuration des variables de déploiement
def resolve_tracking_env(
    name: str,
    default: Optional[str] = None,
    environ: Optional[Mapping[str, str]] = None,
) -> Optional[str]:
    """Return a deployment variable of the environment, for the configuration.

    Registered by the project settings as the configuration resolver
    ``<namespace>.env`` (``${<namespace>.env:MLFLOW_TRACKING_URI,null}``).
    Kedro withholds ``oc.env`` outside the credentials so that no secret
    reaches the parameters; this resolver only reads variables that are not
    secrets: the tracking server URI, the experiment name and the workflow
    identifier, which the Argo rendering sets in every pod, and the bucket
    (``S3_BUCKET``) and endpoint (``AWS_S3_ENDPOINT``) of the object storage,
    set at deployment so that the image holds neither.

    Args:
        name: Variable name, one of :data:`READABLE_ENV_VARIABLES`.
        default: Value returned when the variable is unset or empty.
        environ: Environment mapping; ``os.environ`` when ``None``.

    Returns:
        The value of the variable, else ``default``.

    Raises:
        KeyError: If ``name`` is not a readable variable.

    Examples:
        >>> resolve_tracking_env("WORKFLOW_ID", "local", {"WORKFLOW_ID": "wf-1"})
        'wf-1'
        >>> resolve_tracking_env("MLFLOW_EXPERIMENT_NAME", "example-local", {})
        'example-local'
        >>> resolve_tracking_env("S3_BUCKET", "example-bucket", {"S3_BUCKET": "other-bucket"})
        'other-bucket'
        >>> resolve_tracking_env("PGPASSWORD", None, {})
        Traceback (most recent call last):
        ...
        KeyError: "'PGPASSWORD' is not readable outside the credentials: expected one of ['AWS_S3_ENDPOINT', 'MLFLOW_EXPERIMENT_NAME', 'MLFLOW_TRACKING_URI', 'S3_BUCKET', 'WORKFLOW_ID']"
    """
    if name not in READABLE_ENV_VARIABLES:
        raise KeyError(
            f"{name!r} is not readable outside the credentials: expected one of "
            f"{sorted(READABLE_ENV_VARIABLES)}"
        )
    value = (os.environ if environ is None else environ).get(name)
    return value if value else default


# Fonction de résolution de l'environnement Kedro
def resolve_env(env: Optional[str] = None, package: Optional[str] = None) -> str:
    """Return the Kedro environment to load.

    Args:
        env: Explicit environment; when ``None``, ``KEDRO_ENV`` is used, and
            the default run environment of the project settings when unset.
        package: Project package (see :func:`project_package`).

    Returns:
        The environment name.

    Examples:
        >>> resolve_env("staging")
        'staging'
    """
    if env:
        return env
    if os.environ.get(KEDRO_ENV_VARIABLE):
        return str(os.environ[KEDRO_ENV_VARIABLE])
    return str(project_settings_module(package).CONFIG_LOADER_ARGS["default_run_env"])


# Fonction de localisation de la source de configuration
def conf_source_path(package: Optional[str] = None) -> Path:
    """Return the configuration directory of the project (``CONF_SOURCE``).

    Args:
        package: Project package (see :func:`project_package`).

    Returns:
        ``<project root>/<CONF_SOURCE>`` when it exists, else the
        ``CONF_SOURCE`` directory of the working directory.
    """
    conf_source = str(project_settings_module(package).CONF_SOURCE)
    candidate = project_path(package) / conf_source
    return candidate if candidate.is_dir() else Path.cwd() / conf_source


# Chargement mis en cache d'une section de configuration
@functools.lru_cache(maxsize=None)
def _cached_section(package: str, conf_source: str, env: str, key: str) -> Dict[str, Any]:
    """Load one configuration section (no copy: callers copy the result)."""
    from kedro.config import OmegaConfigLoader

    # Mêmes arguments que la session Kedro (réglages du projet, source unique)
    arguments = project_settings_module(package).CONFIG_LOADER_ARGS
    loader = OmegaConfigLoader(conf_source=conf_source, env=env, **arguments)
    return dict(loader[key])


# Fonction de chargement d'une section de configuration
def load_config_section(key: str, env: Optional[str] = None, package: Optional[str] = None) -> Dict[str, Any]:
    """Load a configuration section merged as Kedro does (``base`` + environment).

    Args:
        key: Section key of the configuration loader (``"parameters"``,
            ``"catalog"``, ``"argo"``…).
        env: Kedro environment (see :func:`resolve_env`).
        package: Project package (see :func:`project_package`).

    Returns:
        A deep copy of the merged section, interpolations resolved.

    Raises:
        KeyError: If ``key`` is not a configuration pattern of the project.
        kedro.config.MissingConfigException: If no file matches the section.

    Examples:
        >>> load_config_section("parameters", "base")  # doctest: +SKIP
        {...}
    """
    name = project_package(package)
    section = _cached_section(name, str(conf_source_path(name)), resolve_env(env, name), key)
    # Copie profonde : un appelant qui modifie le dictionnaire ne pollue pas le cache
    return copy.deepcopy(section)


# Fonction de chargement des paramètres
def load_parameters(env: Optional[str] = None, package: Optional[str] = None) -> Dict[str, Any]:
    """Load the project parameters as a Kedro session would.

    Every ``<CONF_SOURCE>/<env>/parameters*.yml`` file holds one root key; the
    environment files are merged into ``base`` with the merge strategy of the
    settings ("soft" for the projects built with
    :func:`armature.kedro.settings.project_settings`: recursive merge of
    mappings, lists replaced).

    Args:
        env: Kedro environment; ``KEDRO_ENV``, else the default run
            environment, when ``None``.
        package: Project package (see :func:`project_package`).

    Returns:
        The merged parameters, keyed by root.

    Examples:
        >>> load_parameters("base")["runtime"]  # doctest: +SKIP
        {...}
    """
    return load_config_section("parameters", env, package)
