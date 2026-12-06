"""mkdocs plugin of the documentation site of a project built on armature.

The site of a project mixes pages the project writes (``docs/``) and pages
generated from the code and the configuration. Generated pages are never
written into ``docs/``: a copy would diverge from the code it describes. The
plugin injects them while mkdocs builds the site:

* the parameter reference page (one table per root key of the
  ``parameters_*.yml`` files of the base configuration, with the YAML comment
  of each key), added to the files of the site before the navigation is built,
  so that ``nav`` can cite it by its path;
* the static rendering of kedro-viz (``kedro viz build``), copied after the
  build into a folder of the site.

Declared in ``mkdocs.yml``::

    plugins:
      - search
      - armature:
          namespace: example        # group of the project commands (`kedro example …`)
          configuration_page: configuration.md
          kedro_viz: true
          kedro_viz_dir: pipeline

Needs the ``docs`` extra (mkdocs, kedro-viz, ruamel.yaml).
"""
# Importation des modules
# Modules de base
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from mkdocs.config import config_options
from mkdocs.config.base import Config
from mkdocs.config.defaults import MkDocsConfig
from mkdocs.exceptions import PluginError
from mkdocs.plugins import BasePlugin
from mkdocs.structure.files import File, Files

# Journal du plugin (préfixe `mkdocs.plugins.` : affiché par mkdocs comme ses messages)
LOGGER = logging.getLogger("mkdocs.plugins.armature")
# Dossier de sortie de `kedro viz build`, fixe (« build » dans le dossier courant) : la
# commande n'offre pas d'option pour le changer
KEDRO_VIZ_BUILD_DIR = "build"
# Variables d'environnement de la construction : ni télémétrie Kedro, ni message d'aide
# de MLflow dans la sortie
BUILD_ENVIRONMENT: Dict[str, str] = {"KEDRO_DISABLE_TELEMETRY": "true", "MLFLOW_DISABLE_AGENT_HINT": "1"}


# Options du plugin
class ArmaturePluginConfig(Config):
    """Options of the ``armature`` mkdocs plugin.

    Attributes:
        namespace: Group of the project commands (``kedro <namespace> …``),
            named in the introduction of the parameter reference page.
        package: Python package of the Kedro project; found from the working
            directory when empty.
        configuration_page: Path, relative to ``docs/``, of the generated
            parameter reference page; empty to generate none.
        source_dir: Folder of the ``parameters_*.yml`` files, relative to the
            project root; the base environment of the configuration when empty.
        max_value_length: Maximum number of characters of a displayed value.
        kedro_viz: Whether to build kedro-viz and copy it into the site.
        kedro_viz_dir: Folder of the site receiving the kedro-viz rendering.
    """

    namespace = config_options.Type(str)
    package = config_options.Type(str, default="")
    configuration_page = config_options.Type(str, default="configuration.md")
    source_dir = config_options.Type(str, default="")
    max_value_length = config_options.Type(int, default=160)
    kedro_viz = config_options.Type(bool, default=True)
    kedro_viz_dir = config_options.Type(str, default="pipeline")


# Plugin mkdocs
class ArmaturePlugin(BasePlugin[ArmaturePluginConfig]):
    """Inject the generated pages of a project into its documentation site.

    Examples:
        In ``mkdocs.yml``::

            plugins:
              - armature:
                  namespace: example
    """

    # Fonction d'ajout des pages générées aux fichiers du site
    def on_files(self, files: Files, *, config: MkDocsConfig) -> Files:
        """Add the parameter reference page to the files of the site.

        A page of the same path written in ``docs/`` (for instance by the
        ``docs-config`` command) is replaced: the generated page always
        reflects the current configuration.

        Args:
            files: Files collected from ``docs/``.
            config: Configuration of the site.

        Returns:
            The files, generated page included.

        Raises:
            PluginError: If the configuration holds no parameter file or
                ``ruamel.yaml`` is missing.
        """
        page_path = self.config.configuration_page
        if not page_path:
            return files
        content = self.configuration_page()
        existing = files.get_file_from_path(page_path)
        if existing is not None:
            LOGGER.info("armature: %s of docs/ replaced by the generated page", page_path)
            files.remove(existing)
        files.append(File.generated(config, page_path, content=content))
        return files

    # Fonction de génération de la page de référence des paramètres
    def configuration_page(self) -> str:
        """Build the parameter reference page of the project.

        Returns:
            The Markdown page.

        Raises:
            PluginError: If the configuration holds no parameter file or
                ``ruamel.yaml`` is missing.
        """
        from armature.kedro.config import conf_source_path, project_path, project_settings_module
        from armature.kedro.docs_config import build_configuration_page

        package = self.config.package or None
        root = project_path(package)
        if self.config.source_dir:
            folder = root / self.config.source_dir
        else:
            base_env = str(project_settings_module(package).CONFIG_LOADER_ARGS["base_env"])
            folder = conf_source_path(package) / base_env
        try:
            return build_configuration_page(
                folder,
                max_value_length=self.config.max_value_length,
                source_label=_relative_label(folder, root),
                command=f"kedro {self.config.namespace} docs-config",
            )
        except (FileNotFoundError, ImportError) as error:
            raise PluginError(f"armature: parameter reference page not generated: {error}") from error

    # Fonction de copie du rendu kedro-viz dans le site
    def on_post_build(self, *, config: MkDocsConfig) -> None:
        """Build kedro-viz and copy it into the site.

        Runs after ``mkdocs build``, which empties the site folder: the
        rendering is copied last.

        Args:
            config: Configuration of the site.

        Raises:
            PluginError: If ``kedro viz build`` fails or produces no ``index.html``.
        """
        if not self.config.kedro_viz:
            return
        root = Path(config.config_file_path).resolve().parent
        target = Path(config.site_dir) / self.config.kedro_viz_dir
        build_kedro_viz(root, target)


# Fonction de construction et de copie de kedro-viz
def build_kedro_viz(root: Path, target: Path, environ: Optional[Dict[str, Any]] = None) -> Path:
    """Run ``kedro viz build`` in a project and copy its output into ``target``.

    The previous output is removed first: kedro-viz names its assets with a
    hash, so stale files would otherwise be copied into the site.

    Args:
        root: Root of the Kedro project (working directory of the command).
        target: Folder of the site receiving the rendering (replaced).
        environ: Environment of the command; the current one, telemetry off,
            when omitted.

    Returns:
        The path of the copied ``index.html``.

    Raises:
        PluginError: If the command fails or produces no ``index.html``.
    """
    output = root / KEDRO_VIZ_BUILD_DIR
    shutil.rmtree(output, ignore_errors=True)
    environment = {**os.environ, **BUILD_ENVIRONMENT} if environ is None else dict(environ)
    LOGGER.info("armature: kedro viz build")
    completed = subprocess.run(
        [sys.executable, "-m", "kedro", "viz", "build"], cwd=root, env=environment, check=False,
    )
    if completed.returncode != 0:
        raise PluginError(f"armature: `kedro viz build` failed (exit code {completed.returncode})")
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(output, target)
    index = target / "index.html"
    if not index.is_file():
        raise PluginError(f"armature: kedro-viz rendering without index.html in {target}")
    return index


# Fonction d'affichage d'un dossier relatif à la racine du projet
def _relative_label(folder: Path, root: Path) -> str:
    """Return ``folder`` relative to ``root`` (POSIX separators), else as given.

    Examples:
        >>> _relative_label(Path("/repo/conf/base"), Path("/repo"))
        'conf/base'
    """
    try:
        return folder.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return folder.as_posix()
