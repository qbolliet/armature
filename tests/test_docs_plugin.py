"""Plugin mkdocs ``armature`` : pages générées injectées à la construction du site.

La page de référence des paramètres est ajoutée aux fichiers du site sans être écrite
dans ``docs/`` ; le rendu kedro-viz est copié dans le site. Les tests construisent un
site temporaire (kedro-viz simulé).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

# Construction du site : extra `docs`
pytest.importorskip("mkdocs")
pytest.importorskip("ruamel.yaml")

from mkdocs.commands.build import build  # noqa: E402
from mkdocs.config import load_config  # noqa: E402
from mkdocs.exceptions import Abort, PluginError  # noqa: E402

import armature.kedro.config as project_config  # noqa: E402
from armature.docs_site import plugin as docs_plugin  # noqa: E402
from armature.docs_site.build import build_command, missing_modules  # noqa: E402


@pytest.fixture
def site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Projet temporaire : un fichier de paramètres, une page écrite, ``mkdocs.yml``."""
    (tmp_path / "conf" / "base").mkdir(parents=True)
    (tmp_path / "conf" / "base" / "parameters_x.yml").write_text(
        "x:\n  # Seuil des alertes\n  limit: 3\n", encoding="utf-8"
    )
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "index.md").write_text("# Accueil\n\n[Paramètres](configuration.md)\n", encoding="utf-8")
    (tmp_path / "mkdocs.yml").write_text(
        "site_name: example\n"
        "plugins:\n"
        "  - armature:\n"
        "      namespace: example\n"
        "      source_dir: conf/base\n"
        "      kedro_viz: false\n"
        "      pages: [configuration]\n"
        "nav:\n"
        "  - Accueil: index.md\n"
        "  - Paramètres: configuration.md\n",
        encoding="utf-8",
    )
    # Racine du projet : le dossier temporaire (aucun projet Kedro installé à résoudre)
    monkeypatch.setattr(project_config, "project_path", lambda package=None: tmp_path)
    return tmp_path


def test_generated_page_is_in_the_site_not_in_docs(site: Path) -> None:
    """La page de référence est construite (lien de `nav` résolu en mode strict) sans
    apparaître dans ``docs/``."""
    build(load_config(str(site / "mkdocs.yml"), strict=True))
    html = (site / "site" / "configuration" / "index.html").read_text(encoding="utf-8")
    assert "x.limit" in html and "Seuil des alertes" in html and "kedro example docs-config" in html
    assert sorted(path.name for path in (site / "docs").iterdir()) == ["index.md"]


def test_written_page_is_replaced(site: Path) -> None:
    """Une page du même nom écrite dans ``docs/`` est remplacée par la page générée."""
    (site / "docs" / "configuration.md").write_text("# Ancienne page\n", encoding="utf-8")
    build(load_config(str(site / "mkdocs.yml"), strict=True))
    html = (site / "site" / "configuration" / "index.html").read_text(encoding="utf-8")
    assert "Ancienne page" not in html and "x.limit" in html


def test_missing_parameters_fail_the_build(site: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Un dossier sans fichier de paramètres fait échouer la construction (erreur du plugin
    journalisée, construction interrompue par mkdocs)."""
    (site / "conf" / "base" / "parameters_x.yml").unlink()
    with pytest.raises(Abort):
        build(load_config(str(site / "mkdocs.yml")))
    assert "parameter reference page not generated" in caplog.text


def test_kedro_viz_is_built_then_copied(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """La sortie de ``kedro viz build`` (précédente supprimée) est copiée dans le site."""
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "stale.js").write_text("", encoding="utf-8")
    calls = []

    def _fake_run(command, cwd, env, check):
        calls.append(command)
        (Path(cwd) / "build").mkdir()
        (Path(cwd) / "build" / "index.html").write_text("<html></html>", encoding="utf-8")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(docs_plugin.subprocess, "run", _fake_run)
    index = docs_plugin.build_kedro_viz(tmp_path, tmp_path / "site" / "pipeline", environ={})
    assert index.is_file() and calls[0][-3:] == ["kedro", "viz", "build"]
    assert not (tmp_path / "site" / "pipeline" / "stale.js").exists()


def test_kedro_viz_failure_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Un échec de ``kedro viz build`` fait échouer la construction."""
    monkeypatch.setattr(
        docs_plugin.subprocess, "run", lambda command, **kwargs: subprocess.CompletedProcess(command, 2)
    )
    with pytest.raises(PluginError, match="kedro viz build"):
        docs_plugin.build_kedro_viz(tmp_path, tmp_path / "site" / "pipeline", environ={})


def test_build_command_and_extra() -> None:
    """La commande est ``mkdocs build`` stricte ; l'extra `docs` est installé ici."""
    assert build_command(Path("mkdocs.yml"), strict=False)[-4:] == ["mkdocs", "build", "--config-file", "mkdocs.yml"]
    assert missing_modules() == []
