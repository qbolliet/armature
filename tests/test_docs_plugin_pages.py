"""Pages générées du plugin mkdocs ``armature`` et marqueur de navigation.

Les fonctions de rendu sont testées sur des données jouets (catalogue, DAG rendu de
référence, chart d'exemple du dépôt) ; une construction stricte d'un site temporaire
vérifie que le marqueur ``"armature:"`` de ``nav`` est remplacé par les pages générées,
sans qu'aucune ne soit écrite dans ``docs/``.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Dict

import pytest

# Construction du site : extra `docs`
pytest.importorskip("mkdocs")
pytest.importorskip("ruamel.yaml")

from mkdocs.commands.build import build  # noqa: E402
from mkdocs.config import load_config  # noqa: E402

from armature.docs_site import pages  # noqa: E402
from armature.docs_site.pages import GeneratedPage, expand_nav  # noqa: E402
from armature.docs_site.plugin import ArmaturePlugin  # noqa: E402

REPOSITORY = Path(__file__).resolve().parents[1]
GOLDEN_DAG = REPOSITORY / "tests" / "deploy" / "golden" / "toy" / "dag-toy.yaml"
EXAMPLE_CHART = REPOSITORY / "helm" / "tests" / "example"

# Configuration jouet du projet : catalogue et bloc `workflow` d'`argo.yml`
CATALOG: Dict[str, Any] = {
    "_anchor": {"type": "ignored"},
    "series.observations": {
        "type": "armature.kedro.datasets.DuckLakeTableDataset",
        "location": {"dbname": "example_series", "schema": "observations", "data_path": "example/series/"},
    },
    "state.forecasts": {
        "type": "armature.kedro.datasets.FreshnessRegistryDataset",
        "path_template": "example/state/forecasts/{series}.json",
    },
    "mlflow.metrics.{node}": {"type": "armature.kedro.mlflow_datasets.MlflowRunMetricsDataset"},
}
ARGO: Dict[str, Any] = {
    "workflow": {
        "chart": "example-pipeline",
        "entry_points": {"monthly": {"tag": "cadence.monthly", "schedule": "0 6 5 * *"}},
    }
}

PAGES = [GeneratedPage("catalog", "Catalogue", "armature/catalog.md"),
         GeneratedPage("links", "Liens", "armature/links.md")]


def test_bare_marker_becomes_a_titled_section() -> None:
    nav, found = expand_nav(["index.md", "armature:"], PAGES)
    assert found
    assert nav == ["index.md", {"Référence du projet": [
        {"Catalogue": "armature/catalog.md"}, {"Liens": "armature/links.md"}]}]


def test_titled_and_nested_markers_keep_their_title() -> None:
    nav, found = expand_nav([{"Exploitation": ["ops.md", {"Généré": "armature:"}]}], PAGES)
    assert found
    assert nav == [{"Exploitation": ["ops.md", {"Généré": [
        {"Catalogue": "armature/catalog.md"}, {"Liens": "armature/links.md"}]}]}]


def test_navigation_without_marker_is_unchanged() -> None:
    assert expand_nav(["index.md", {"A": "a.md"}], PAGES) == (["index.md", {"A": "a.md"}], False)
    assert expand_nav(None, PAGES) == (None, False)


def test_catalog_page_lists_datasets_and_skips_anchors() -> None:
    page = pages.catalog_page(CATALOG, source_label="config/base")
    assert "| `series.observations` | `DuckLakeTableDataset` | `example_series : observations.fact_table (example/series/)` |" in page
    assert "`example/state/forecasts/{series}.json`" in page
    assert "`mlflow.metrics.{node}`" in page
    assert "_anchor" not in page


def test_schedules_page_shows_entry_points_tasks_and_graph(tmp_path: Path) -> None:
    (tmp_path / "files").mkdir()
    shutil.copy(GOLDEN_DAG, tmp_path / "files" / "dag-toy.yaml")
    dags = pages.read_dags(tmp_path)
    assert list(dags) == ["toy"]
    page = pages.schedules_page(ARGO["workflow"]["entry_points"], dags, chart="helm/x", namespace="example")
    assert "| `monthly` | `cadence.monthly` | `0 6 5 * *` |" in page
    assert "## Environnement `toy`" in page and "```mermaid" in page
    # Dépendance tolérante et dépendance stricte : une arête chacune
    assert "download_toy --> publish_toy" in page and "compute_toy --> publish_toy" in page
    assert "### Gestionnaire de sortie" in page and "`cleanup-toy`" in page
    assert "Mutex : `toy-serving`." in page


def test_chart_page_renders_the_commented_values() -> None:
    page = pages.chart_page(EXAMPLE_CHART, chart_label="helm/tests/example")
    assert "# Valeurs du chart backend" in page
    assert "`workflow.name`" in page and "`\"example-pipeline\"`" in page


def test_chart_page_requires_values(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        pages.chart_page(tmp_path, chart_label="x")


def test_links_and_pipeline_pages() -> None:
    assert "Aucun lien déclaré." in pages.links_page({"Vide": ""})
    assert pages.site_root_prefix("armature/pipeline/") == "../../"
    assert 'src="../pipeline/index.html"' in pages.pipeline_page("../pipeline/index.html")


@pytest.fixture
def marker_site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Site temporaire : configuration jouette, chart jouet, marqueur dans ``nav``."""
    (tmp_path / "conf" / "base").mkdir(parents=True)
    (tmp_path / "conf" / "base" / "parameters_x.yml").write_text("x:\n  limit: 3\n", encoding="utf-8")
    chart = tmp_path / "helm" / "example-pipeline"
    (chart / "files").mkdir(parents=True)
    shutil.copy(GOLDEN_DAG, chart / "files" / "dag-toy.yaml")
    shutil.copy(EXAMPLE_CHART / "values.yaml", chart / "values.yaml")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "index.md").write_text("# Accueil\n", encoding="utf-8")
    (tmp_path / "mkdocs.yml").write_text(
        "site_name: example\n"
        "use_directory_urls: false\n"
        "plugins:\n"
        "  - armature:\n"
        "      namespace: example\n"
        "      source_dir: conf/base\n"
        "      configuration_page: armature/configuration.md\n"
        "      kedro_viz: false\n"
        "      links:\n"
        "        Suivi: https://tracking.example.org\n"
        "nav:\n"
        "  - Accueil: index.md\n"
        "  - Référence: \"armature:\"\n",
        encoding="utf-8",
    )
    # Projet sans paquet Kedro : racine et sections de configuration simulées
    import armature.kedro.config as project_config

    monkeypatch.setattr(project_config, "project_path", lambda package=None: tmp_path)
    sections = {"catalog": CATALOG, "argo": ARGO}
    monkeypatch.setattr(ArmaturePlugin, "_section", lambda self, key: sections[key])
    monkeypatch.setattr(ArmaturePlugin, "_conf_label", lambda self: "conf/base")
    return tmp_path


def test_marker_places_every_generated_page_in_a_strict_build(marker_site: Path) -> None:
    config = load_config(str(marker_site / "mkdocs.yml"), strict=True)
    build(config)
    site = marker_site / "site"
    for name in ("configuration", "catalog", "schedules", "chart", "links"):
        assert (site / "armature" / f"{name}.html").is_file(), name
    # Pipeline interactif absent sans kedro-viz
    assert not (site / "armature" / "pipeline.html").exists()
    index = (site / "index.html").read_text(encoding="utf-8")
    assert "armature/catalog.html" in index and "Référence" in index
    assert "https://tracking.example.org" in (site / "armature" / "links.html").read_text(encoding="utf-8")
    # Aucune page générée écrite dans `docs/`
    assert sorted(path.name for path in (marker_site / "docs").iterdir()) == ["index.md"]


def test_pages_option_limits_the_generated_pages(marker_site: Path) -> None:
    text = (marker_site / "mkdocs.yml").read_text(encoding="utf-8")
    (marker_site / "mkdocs.yml").write_text(
        text.replace("      kedro_viz: false\n", "      kedro_viz: false\n      pages: [links]\n"), encoding="utf-8"
    )
    build(load_config(str(marker_site / "mkdocs.yml"), strict=True))
    generated = sorted(path.name for path in (marker_site / "site" / "armature").glob("*.html"))
    assert generated == ["links.html"]
