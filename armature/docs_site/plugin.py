"""mkdocs plugin of the documentation site of a project built on armature.

The site of a project mixes pages the project writes (``docs/``) and pages
generated from the code and the configuration. Generated pages are never
written into ``docs/``: a copy would diverge from the code it describes, and
``copier update`` would raise conflicts on it. The plugin injects them while
mkdocs builds the site:

* the parameter reference page (one table per root key of the
  ``parameters_*.yml`` files of the base configuration, with the YAML comment
  of each key);
* the data catalog, the cadences and rendered DAG, the values of the backend
  chart, the links of the project and the entry page of kedro-viz (see
  :mod:`armature.docs_site.pages`);
* the static rendering of kedro-viz (``kedro viz build``), copied after the
  build into a folder of the site.

The pages are added to the files of the site before the navigation is built:
``nav`` cites them by path, or places them all with the ``"armature:"`` marker
(a string: mkdocs refuses a navigation entry without value).

Declared in ``mkdocs.yml``::

    plugins:
      - search
      - armature:
          namespace: example        # group of the project commands (`kedro example …`)
          configuration_page: armature/configuration.md
          links:
            Suivi MLflow: https://mlflow.example.org
    nav:
      - Accueil: index.md
      - Référence du projet: "armature:"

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
from typing import Any, Dict, List, Optional

from mkdocs.config import config_options
from mkdocs.config.base import Config
from mkdocs.config.defaults import MkDocsConfig
from mkdocs.exceptions import PluginError
from mkdocs.plugins import BasePlugin
from mkdocs.structure.files import File, Files

from armature.docs_site.pages import (
    GeneratedPage,
    catalog_page,
    chart_page,
    expand_nav,
    links_page,
    pipeline_page,
    read_dags,
    schedules_page,
    site_root_prefix,
)

# Journal du plugin (préfixe `mkdocs.plugins.` : affiché par mkdocs comme ses messages)
LOGGER = logging.getLogger("mkdocs.plugins.armature")
# Dossier de sortie de `kedro viz build`, fixe (« build » dans le dossier courant) : la
# commande n'offre pas d'option pour le changer
KEDRO_VIZ_BUILD_DIR = "build"
# Variables d'environnement de la construction : ni télémétrie Kedro, ni message d'aide
# de MLflow dans la sortie
BUILD_ENVIRONMENT: Dict[str, str] = {"KEDRO_DISABLE_TELEMETRY": "true", "MLFLOW_DISABLE_AGENT_HINT": "1"}
# Pages générées, dans l'ordre de la navigation : clé de l'option `pages`, titre, nom du
# fichier dans le dossier des pages générées (la page des paramètres a son propre chemin)
PAGE_KEYS = ("configuration", "catalog", "schedules", "chart", "links", "pipeline")
_PAGE_TITLES: Dict[str, str] = {
    "configuration": "Configuration",
    "catalog": "Catalogue de données",
    "schedules": "Cadences et DAG",
    "chart": "Valeurs du chart",
    "links": "Liens",
    "pipeline": "Pipeline interactif",
}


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
        generated_dir: Folder, relative to ``docs/``, of the generated pages other
            than the parameter reference.
        chart_dir: Folder of the backend chart, relative to the project root;
            ``helm/<workflow.chart>`` of ``argo.yml`` when empty.
        links: Links of the project (title → URL) listed by the links page.
        pages: Generated pages, among ``configuration``, ``catalog``,
            ``schedules``, ``chart``, ``links`` and ``pipeline`` (the last one
            only when ``kedro_viz`` is set).
    """

    namespace = config_options.Type(str)
    package = config_options.Type(str, default="")
    configuration_page = config_options.Type(str, default="configuration.md")
    source_dir = config_options.Type(str, default="")
    max_value_length = config_options.Type(int, default=160)
    kedro_viz = config_options.Type(bool, default=True)
    kedro_viz_dir = config_options.Type(str, default="pipeline")
    generated_dir = config_options.Type(str, default="armature")
    chart_dir = config_options.Type(str, default="")
    links = config_options.Type(dict, default={})
    pages = config_options.ListOfItems(config_options.Choice(PAGE_KEYS), default=list(PAGE_KEYS))


# Plugin mkdocs
class ArmaturePlugin(BasePlugin[ArmaturePluginConfig]):
    """Inject the generated pages of a project into its documentation site.

    Examples:
        In ``mkdocs.yml``::

            plugins:
              - armature:
                  namespace: example
    """

    # Liste des pages générées
    def generated_pages(self) -> List[GeneratedPage]:
        """Return the pages the plugin generates, in navigation order.

        Returns:
            One page per key of the ``pages`` option; the parameter reference
            only when ``configuration_page`` is set, kedro-viz only when
            ``kedro_viz`` is set.
        """
        folder = self.config.generated_dir.strip("/")
        pages: List[GeneratedPage] = []
        for key in PAGE_KEYS:
            if key not in self.config.pages:
                continue
            if key == "configuration":
                if self.config.configuration_page:
                    pages.append(GeneratedPage(key, _PAGE_TITLES[key], self.config.configuration_page))
                continue
            if key == "pipeline" and not self.config.kedro_viz:
                continue
            path = f"{folder}/{key}.md" if folder else f"{key}.md"
            pages.append(GeneratedPage(key, _PAGE_TITLES[key], path))
        return pages

    # Fonction de remplacement du marqueur de navigation
    def on_config(self, config: MkDocsConfig) -> MkDocsConfig:
        """Replace the ``"armature:"`` marker of ``nav`` by the generated pages.

        Args:
            config: Configuration of the site.

        Returns:
            The configuration, navigation expanded.
        """
        config.nav, found = expand_nav(config.nav, self.generated_pages())
        if found:
            LOGGER.info("armature: generated pages placed at the `armature:` marker of nav")
        return config

    # Fonction d'ajout des pages générées aux fichiers du site
    def on_files(self, files: Files, *, config: MkDocsConfig) -> Files:
        """Add the generated pages to the files of the site.

        A page of the same path written in ``docs/`` (for instance by the
        ``docs-config`` command) is replaced: the generated page always
        reflects the current code and configuration.

        Args:
            files: Files collected from ``docs/``.
            config: Configuration of the site.

        Returns:
            The files, generated pages included.

        Raises:
            PluginError: If a page cannot be generated (no parameter file, no
                catalog, no chart values, ``ruamel.yaml`` missing…).
        """
        for page in self.generated_pages():
            existing = files.get_file_from_path(page.path)
            if existing is not None:
                LOGGER.info("armature: %s of docs/ replaced by the generated page", page.path)
                files.remove(existing)
            generated = File.generated(config, page.path, content="")
            generated.content_string = self.page_content(page, generated.url)
            files.append(generated)
        return files

    # Fonction de génération d'une page
    def page_content(self, page: GeneratedPage, url: str) -> str:
        """Build the Markdown content of a generated page.

        Args:
            page: Generated page.
            url: URL of the page in the site (relative links to the site root).

        Returns:
            The Markdown page.

        Raises:
            PluginError: If the page cannot be generated.
        """
        try:
            if page.key == "configuration":
                return self.configuration_page()
            if page.key == "catalog":
                return catalog_page(self._section("catalog"), source_label=self._conf_label())
            if page.key == "schedules":
                chart = self._chart_dir()
                entry_points = (self._section("argo").get("workflow") or {}).get("entry_points") or {}
                return schedules_page(
                    entry_points, read_dags(chart), chart=self._label(chart), namespace=self.config.namespace,
                )
            if page.key == "chart":
                chart = self._chart_dir()
                return chart_page(chart, chart_label=self._label(chart), max_value_length=self.config.max_value_length)
            if page.key == "links":
                return links_page({str(title): str(value or "") for title, value in self.config.links.items()})
            return pipeline_page(f"{site_root_prefix(url)}{self.config.kedro_viz_dir.strip('/')}/index.html")
        except PluginError:
            raise
        except Exception as error:  # noqa: BLE001 - toute erreur de la page arrête la construction
            raise PluginError(f"armature: page {page.path} not generated: {error}") from error

    # Racine et configuration du projet
    def _root(self) -> Path:
        """Return the root of the Kedro project."""
        from armature.kedro.config import project_path

        return project_path(self.config.package or None)

    def _label(self, path: Path) -> str:
        """Return a path relative to the project root, for display."""
        return _relative_label(path, self._root())

    def _conf_label(self) -> str:
        """Return the base configuration folder relative to the project root."""
        from armature.kedro.config import conf_source_path, project_settings_module

        package = self.config.package or None
        base_env = str(project_settings_module(package).CONFIG_LOADER_ARGS.get("base_env", "base"))
        return self._label(conf_source_path(package) / base_env)

    def _section(self, key: str) -> Dict[str, Any]:
        """Load a configuration section of the default run environment (``base``
        merged with it, usually empty), as a Kedro session would."""
        from armature.kedro.config import load_config_section, project_settings_module

        package = self.config.package or None
        env = str(project_settings_module(package).CONFIG_LOADER_ARGS.get("default_run_env", "local"))
        return load_config_section(key, env, package)

    def _chart_dir(self) -> Path:
        """Return the folder of the backend chart."""
        if self.config.chart_dir:
            return self._root() / self.config.chart_dir
        chart = (self._section("argo").get("workflow") or {}).get("chart")
        if not chart:
            raise PluginError("armature: no chart_dir option and no workflow.chart in argo.yml")
        return self._root() / "helm" / str(chart)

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
