"""Generated pages of the documentation site of a project built on armature.

Each function renders one page from what the project already declares, so
that the page cannot drift from the code or the configuration:

* :func:`catalog_page` — the datasets of the Kedro catalog (type, DuckLake
  location, freshness registry, file);
* :func:`schedules_page` — the entry points of ``argo.yml`` and, for each
  rendered DAG data file of the backend chart, its tasks and a dependency graph;
* :func:`chart_page` — the values of the backend chart, with their comments;
* :func:`links_page` — the links declared in ``mkdocs.yml`` (tracking server,
  workflow interface, frontend, repository);
* :func:`pipeline_page` — the entry page of the static kedro-viz rendering.

:func:`expand_nav` replaces the ``"armature:"`` marker of the ``nav`` of
``mkdocs.yml`` by the section listing these pages. The functions are pure
(data in, Markdown out) except :func:`read_dags` and :func:`chart_page`, which
read files of the chart.
"""
# Importation des modules
# Modules de base
from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import yaml

# Marqueur de `nav` remplacé par la section des pages générées : une chaîne, car mkdocs
# refuse une entrée de navigation de valeur nulle (`- armature:`)
NAV_MARKER = "armature:"
# Titre de la section quand le marqueur est une entrée sans titre
DEFAULT_SECTION_TITLE = "Référence du projet"
# Motif des fichiers de DAG rendus dans le chart (`render-argo`)
DAG_FILES_GLOB = "dag-*.yaml"
# Préréglages de valeurs listés à côté de `values.yaml`
PRESET_FILES_GLOB = "values-*.yaml"
# Référence à une tâche amont dans une expression `depends` d'Argo
_DEPENDENCY = re.compile(r"([A-Za-z0-9][A-Za-z0-9_-]*)\.(?:Succeeded|Failed|Errored|Skipped|Omitted)")

# Avertissement commun : la page ne se modifie pas à la main
_GENERATED_NOTE = (
    "Page **générée** par le plugin mkdocs `armature` à la construction du site : elle "
    "n'existe pas dans `docs/` et se modifie à sa source ({source})."
)


# Page générée : titre de navigation et chemin dans le site
@dataclass(frozen=True)
class GeneratedPage:
    """A page the plugin adds to the site.

    Attributes:
        key: Identifier of the page in the ``pages`` option of the plugin.
        title: Title of the page in the navigation.
        path: Path of the page, relative to ``docs/`` (never written there).

    Examples:
        >>> GeneratedPage("catalog", "Catalogue de données", "armature/catalog.md").path
        'armature/catalog.md'
    """

    key: str
    title: str
    path: str


# Fonction de remplacement du marqueur de navigation
def expand_nav(nav: Optional[List[Any]], pages: Sequence[GeneratedPage]) -> Tuple[Optional[List[Any]], bool]:
    """Replace the ``"armature:"`` marker of a navigation by the generated pages.

    The marker is either a bare entry (``- "armature:"``), which becomes a
    section titled « Référence du projet », or the value of a titled entry
    (``- Référence: "armature:"``), whose title is kept. It is searched at
    every level of the navigation.

    Args:
        nav: The ``nav`` of ``mkdocs.yml`` (``None`` when absent).
        pages: Generated pages, in navigation order.

    Returns:
        The new navigation and whether a marker was found.

    Examples:
        >>> pages = [GeneratedPage("links", "Liens", "armature/links.md")]
        >>> expand_nav(["index.md", {"Projet": "armature:"}], pages)
        (['index.md', {'Projet': [{'Liens': 'armature/links.md'}]}], True)
        >>> expand_nav(["index.md"], pages)
        (['index.md'], False)
    """
    if nav is None:
        return None, False
    section = [{page.title: page.path} for page in pages]
    found = False

    def _walk(items: List[Any]) -> List[Any]:
        nonlocal found
        result: List[Any] = []
        for item in items:
            if isinstance(item, str) and item.strip() == NAV_MARKER:
                found = True
                result.append({DEFAULT_SECTION_TITLE: list(section)})
            elif isinstance(item, dict):
                title, value = next(iter(item.items()))
                if isinstance(value, str) and value.strip() == NAV_MARKER:
                    found = True
                    result.append({title: list(section)})
                elif isinstance(value, list):
                    result.append({title: _walk(value)})
                else:
                    result.append(item)
            else:
                result.append(item)
        return result

    return _walk(list(nav)), found


# Cellule de tableau en code
def _code(text: Any) -> str:
    """Wrap a value in a code span for a table cell (empty for ``None`` or ``""``).

    Examples:
        >>> _code("a.b"), _code(None)
        ('`a.b`', '')
    """
    if text is None or text == "":
        return ""
    text = str(text)
    return f"`` {text} ``" if "`" in text else f"`{text}`"


# Description de l'emplacement d'un dataset
def describe_dataset(entry: Mapping[str, Any]) -> Tuple[str, str]:
    """Return the short type and the location of a catalog entry.

    Args:
        entry: Catalog entry (``type`` and its arguments).

    Returns:
        The last component of the type, and a readable location: DuckLake
        catalog, schema and table; registry path; file path or folder; client
        factory.

    Examples:
        >>> describe_dataset({"type": "armature.kedro.datasets.DuckLakeTableDataset",
        ...     "location": {"dbname": "db", "schema": "s", "data_path": "p/"}})
        ('DuckLakeTableDataset', 'db : s.fact_table (p/)')
        >>> describe_dataset({"type": "MemoryDataset"})
        ('MemoryDataset', '')
    """
    kind = str(entry.get("type", "")).rsplit(".", 1)[-1]
    location = entry.get("location")
    if isinstance(location, Mapping):
        table = f"{location.get('schema', '')}.{location.get('table', 'fact_table')}"
        where = f"{location.get('dbname', '')} : {table}"
        if location.get("data_path"):
            where += f" ({location['data_path']})"
        return kind, where
    for key in ("path_template", "filepath", "path", "folder", "factory"):
        if entry.get(key):
            return kind, str(entry[key])
    return kind, ""


# Page du catalogue de données
def catalog_page(catalog: Mapping[str, Any], *, source_label: str) -> str:
    """Render the data catalog of the project, one dataset per line.

    Entries whose name starts with ``_`` (YAML anchors) are skipped; factory
    patterns (``mlflow.metrics.{node}``) are listed as declared.

    Args:
        catalog: The catalog section of the base environment.
        source_label: Folder of the catalog, named in the introduction.

    Returns:
        The Markdown page.

    Examples:
        >>> page = catalog_page({"a.b": {"type": "MemoryDataset"}}, source_label="config/base")
        >>> "| `a.b` | `MemoryDataset` |  |" in page
        True
    """
    lines = [
        "# Catalogue de données", "",
        _GENERATED_NOTE.format(source=f"`{source_label}/catalog*.yml`"), "",
        "Datasets de l'environnement `base` ; un autre environnement peut en redéclarer "
        "certains (fusion destructive du catalogue : l'entrée redéclarée remplace celle de "
        "`base`). Les noms entre accolades sont des motifs de fabrique.", "",
        "| Dataset | Type | Emplacement |", "|---|---|---|",
    ]
    for name in sorted(catalog):
        entry = catalog[name]
        if name.startswith("_") or not isinstance(entry, Mapping):
            continue
        kind, where = describe_dataset(entry)
        lines.append(f"| {_code(name)} | {_code(kind)} | {_code(where)} |")
    return "\n".join(lines).rstrip() + "\n"


# Lecture des fichiers de DAG rendus du chart
def read_dags(chart_dir: Path) -> Dict[str, Dict[str, Any]]:
    """Read the DAG data files rendered in a chart, by Kedro environment.

    Args:
        chart_dir: Folder of the backend chart (``helm/<chart>``).

    Returns:
        The parsed files keyed by their ``kedroEnv`` (file name suffix when
        absent), in file name order; empty when the chart holds none.

    Examples:
        >>> read_dags(Path("no/such/chart"))
        {}
    """
    dags: Dict[str, Dict[str, Any]] = {}
    for path in sorted((chart_dir / "files").glob(DAG_FILES_GLOB)):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        env = str(data.get("kedroEnv") or path.stem.removeprefix("dag-"))
        dags[env] = data
    return dags


# Identifiant mermaid d'une tâche
def _mermaid_id(name: str) -> str:
    """Return a mermaid node identifier for a task name (no hyphen).

    Examples:
        >>> _mermaid_id("fit-models")
        'fit_models'
    """
    return re.sub(r"[^A-Za-z0-9_]", "_", name)


# Graphe mermaid d'un point d'entrée
def dependency_graph(tasks: Sequence[Mapping[str, Any]]) -> List[str]:
    """Render the tasks of an entry point as a mermaid flowchart.

    Args:
        tasks: Tasks of the entry point (``name`` and optional ``depends``).

    Returns:
        The lines of a ``mermaid`` code block.

    Examples:
        >>> dependency_graph([{"name": "a"}, {"name": "b", "depends": "a.Succeeded"}])[2]
        '    a["a"]'
    """
    lines = ["```mermaid", "flowchart LR"]
    names = {str(task["name"]) for task in tasks}
    for task in tasks:
        lines.append(f'    {_mermaid_id(str(task["name"]))}["{task["name"]}"]')
    for task in tasks:
        upstream = sorted(set(_DEPENDENCY.findall(str(task.get("depends") or ""))) & names)
        for source in upstream:
            lines.append(f"    {_mermaid_id(source)} --> {_mermaid_id(str(task['name']))}")
    lines.append("```")
    return lines


# Tableau des tâches d'un point d'entrée
def _task_rows(tasks: Sequence[Mapping[str, Any]]) -> List[str]:
    """Render tasks as a table (task, node, experiment, resources, dependencies)."""
    lines = [
        "| Tâche | Nœud Kedro | Expérience MLflow | CPU | Mémoire (Gio) | Tentatives | Mutex | Dépend de |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for task in tasks:
        lines.append(
            f"| {_code(task.get('name'))} | {_code(task.get('node'))} | {_code(task.get('experiment'))} "
            f"| {task.get('cpu', '')} | {task.get('mem', '')} | {task.get('retries', '')} "
            f"| {_code(task.get('mutex'))} | {_code(task.get('depends'))} |"
        )
    return lines


# Page des cadences et du DAG
def schedules_page(
    entry_points: Mapping[str, Mapping[str, Any]],
    dags: Mapping[str, Mapping[str, Any]],
    *,
    chart: str,
    namespace: str,
) -> str:
    """Render the cadences of the project and the rendered DAG of each environment.

    Args:
        entry_points: ``workflow.entry_points`` of ``argo.yml`` (name → ``tag``,
            ``schedule``).
        dags: Rendered DAG data files by Kedro environment (see :func:`read_dags`).
        chart: Folder of the backend chart, named in the page.
        namespace: Group of the project commands (``kedro <namespace> render-argo``).

    Returns:
        The Markdown page.

    Examples:
        >>> page = schedules_page({"monthly": {"tag": "cadence.monthly", "schedule": "0 6 5 * *"}},
        ...     {}, chart="helm/example-pipeline", namespace="example")
        >>> "| `monthly` | `cadence.monthly` | `0 6 5 * *` |" in page
        True
    """
    lines = [
        "# Cadences et DAG", "",
        _GENERATED_NOTE.format(
            source=f"`argo.yml` (bloc `workflow`) et fichiers `{chart}/files/dag-<env>.yaml`, "
            f"rendus par `kedro {namespace} render-argo`"
        ), "",
        "## Points d'entrée", "",
        "Chaque point d'entrée exécute les nœuds portant son tag, selon son cron (fuseau et "
        "suspension réglés par les valeurs du chart).", "",
        "| Point d'entrée | Tag des nœuds | Cron |", "|---|---|---|",
    ]
    for name, spec in entry_points.items():
        lines.append(f"| {_code(name)} | {_code(spec.get('tag'))} | {_code(spec.get('schedule'))} |")
    lines.append("")
    if not dags:
        lines.extend([f"Aucun DAG rendu dans `{chart}/files/`.", ""])
    for env, dag in dags.items():
        lines.extend([f"## Environnement `{env}`", ""])
        for entry_point in dag.get("entryPoints") or []:
            tasks = list(entry_point.get("tasks") or [])
            lines.extend([
                f"### `{entry_point.get('name')}` — `{entry_point.get('cron')}`", "",
                *dependency_graph(tasks), "", *_task_rows(tasks), "",
            ])
        exit_task = dag.get("exit")
        if exit_task:
            lines.extend([
                "### Gestionnaire de sortie", "",
                "Exécuté à la fin de chaque workflow, quel que soit son statut.", "",
                *_task_rows([exit_task]), "",
            ])
        mutexes = dag.get("mutexes") or []
        if mutexes:
            lines.extend(["Mutex : " + ", ".join(_code(name) for name in mutexes) + ".", ""])
    return "\n".join(lines).rstrip() + "\n"


# Page des valeurs du chart
def chart_page(chart_dir: Path, *, chart_label: str, max_value_length: int = 160) -> str:
    """Render the values of the backend chart with their YAML comments.

    Args:
        chart_dir: Folder of the backend chart (``helm/<chart>``).
        chart_label: Folder of the chart shown in the page.
        max_value_length: Maximum length of a displayed value.

    Returns:
        The Markdown page: one table per root key of ``values.yaml``, then the
        list of the presets (``values-*.yaml``).

    Raises:
        FileNotFoundError: If the chart has no ``values.yaml``.
        ImportError: If ``ruamel.yaml`` is not installed.
    """
    from armature.kedro.docs_config import read_sections, render_sections

    values = chart_dir / "values.yaml"
    if not values.is_file():
        raise FileNotFoundError(f"No values.yaml in {chart_dir}")
    lines = [
        "# Valeurs du chart backend", "",
        _GENERATED_NOTE.format(source=f"`{chart_label}/values.yaml`, dont les commentaires "
                               "forment la colonne « Commentaire »"), "",
        "Valeurs par défaut du chart ; un environnement de déploiement les surcharge par ses "
        "propres valeurs (préréglage ci-dessous ou fichier du dépôt plateforme).", "",
    ]
    presets = sorted(path.name for path in chart_dir.glob(PRESET_FILES_GLOB))
    if presets:
        lines.extend(["Préréglages : " + ", ".join(_code(name) for name in presets) + ".", ""])
    lines.extend(render_sections(read_sections(values, max_value_length)))
    return "\n".join(lines).rstrip() + "\n"


# Page des liens
def links_page(links: Mapping[str, str]) -> str:
    """Render the links declared in the plugin options.

    Args:
        links: Title → URL (tracking server, workflow interface, frontend…).
            Entries with an empty URL are skipped.

    Returns:
        The Markdown page.

    Examples:
        >>> "- [Suivi](https://example.org)" in links_page({"Suivi": "https://example.org", "Vide": ""})
        True
    """
    lines = [
        "# Liens", "",
        _GENERATED_NOTE.format(source="option `links` du plugin dans `mkdocs.yml`"), "",
    ]
    declared = [(title, url) for title, url in links.items() if url]
    if declared:
        lines.extend(f"- [{title}]({url})" for title, url in declared)
    else:
        lines.append("Aucun lien déclaré.")
    return "\n".join(lines).rstrip() + "\n"


# Préfixe relatif d'une page vers la racine du site
def site_root_prefix(page_url: str) -> str:
    """Return the relative prefix from a page URL to the root of the site.

    Args:
        page_url: URL of the page relative to the site (``armature/pipeline.html``
            or ``armature/pipeline/``).

    Returns:
        ``../`` repeated once per folder of the page URL.

    Examples:
        >>> site_root_prefix("armature/pipeline.html"), site_root_prefix("armature/pipeline/")
        ('../', '../../')
        >>> site_root_prefix("index.html")
        ''
    """
    folder = posixpath.dirname(page_url)
    return "../" * len([part for part in folder.split("/") if part])


# Page d'accès au rendu kedro-viz
def pipeline_page(viz_href: str) -> str:
    """Render the entry page of the static kedro-viz rendering.

    The link is raw HTML: the rendering is copied into the site after the build,
    so mkdocs would report a Markdown link to it as a missing document.

    Args:
        viz_href: Relative URL of the rendering's ``index.html`` from the page.

    Returns:
        The Markdown page.

    Examples:
        >>> 'href="../pipeline/index.html"' in pipeline_page("../pipeline/index.html")
        True
    """
    return "\n".join([
        "# Pipeline interactif", "",
        _GENERATED_NOTE.format(source="pipelines Kedro du projet, rendus par `kedro viz build`"), "",
        "Vue des pipelines Kedro (nœuds, datasets, paramètres) construite à chaque publication "
        "du site.", "",
        f'<p><a href="{viz_href}" target="_blank">Ouvrir le pipeline dans un nouvel onglet</a></p>', "",
        f'<iframe src="{viz_href}" style="width: 100%; height: 75vh; border: 0;"></iframe>', "",
    ])
