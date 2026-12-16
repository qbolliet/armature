"""Mise à jour d'un projet généré par ``copier update``.

Un projet est généré depuis un instantané du template puis commité ; le template évolue
(nouveau commit de l'instantané). Un projet non modifié reçoit l'évolution sans conflit ;
un fichier modifié localement à l'endroit même de l'évolution reçoit des marqueurs de
conflit. Un projet dont les réponses précèdent la question ``downloads`` garde son choix.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from conftest import git, render_project, snapshot_template

copier = pytest.importorskip("copier")

# Fichier du template modifié par les tests, et son rendu dans le projet
TEMPLATE_PAGE = Path("template") / "docs" / "operations.md.jinja"
PROJECT_PAGE = Path("docs") / "operations.md"


def _update(project: Path) -> None:
    copier.run_update(
        str(project), defaults=True, unsafe=True, overwrite=True, vcs_ref="HEAD", conflict="inline", quiet=True,
    )


def _evolve(source: Path, old: str, new: str) -> None:
    """Commit a change of the template page in the snapshot."""
    page = source / TEMPLATE_PAGE
    text = page.read_text(encoding="utf-8")
    assert old in text
    page.write_text(text.replace(old, new, 1), encoding="utf-8")
    git(source, "commit", "-q", "-am", "evolve template")


@pytest.fixture
def project(tmp_path: Path):
    """Instantané du template et projet généré, commité dans son propre dépôt."""
    source = snapshot_template(tmp_path / "source")
    project = render_project(source, tmp_path / "project", {"project_name": "update-demo"})
    # Dépôt du projet créé par la tâche du template (destination hors de tout dépôt)
    assert (project / ".git").is_dir()
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "generated")
    return source, project


def _conflicted(project: Path):
    return [
        path for path in project.rglob("*")
        if path.is_file() and ".git" not in path.relative_to(project).parts
        and (path.suffix == ".rej" or "<<<<<<<" in path.read_text(encoding="utf-8", errors="ignore"))
    ]


def test_an_unmodified_project_updates_without_conflict(project) -> None:
    source, project = project
    _evolve(source, "# Exploitation\n", "# Exploitation\n\nSection ajoutée par le template.\n")
    _update(project)
    assert "Section ajoutée par le template." in (project / PROJECT_PAGE).read_text(encoding="utf-8")
    assert _conflicted(project) == []


def test_a_locally_modified_line_gets_conflict_markers(project) -> None:
    source, project = project
    page = project / PROJECT_PAGE
    page.write_text(page.read_text(encoding="utf-8").replace("# Exploitation\n", "# Exploitation du projet\n"), encoding="utf-8")
    git(project, "commit", "-q", "-am", "local title")
    _evolve(source, "# Exploitation\n", "# Exploitation du backend\n")
    _update(project)
    text = page.read_text(encoding="utf-8")
    assert "<<<<<<<" in text and ">>>>>>>" in text
    assert "# Exploitation du projet" in text and "# Exploitation du backend" in text
    # Seul le fichier modifié des deux côtés est en conflit
    assert _conflicted(project) == [page]


@pytest.mark.parametrize("downloads", [True, False])
def test_the_former_download_answer_is_taken_over(tmp_path: Path, downloads: bool) -> None:
    source = snapshot_template(tmp_path / "source")
    answers = {"project_name": "update-demo", "downloads": downloads}
    project = render_project(source, tmp_path / "project", answers)
    # Réponses telles qu'enregistrées avant les questions `storage` et `downloads`
    page = project / ".copier-answers.yml"
    recorded = yaml.safe_load(page.read_text(encoding="utf-8"))
    del recorded["storage"], recorded["downloads"]
    recorded["use_statflows_downloads"] = downloads
    page.write_text(yaml.safe_dump(recorded, allow_unicode=True), encoding="utf-8")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "generated")
    _evolve(source, "# Exploitation\n", "# Exploitation\n\nSection ajoutée par le template.\n")

    _update(project)

    updated = yaml.safe_load(page.read_text(encoding="utf-8"))
    assert updated["downloads"] is downloads and updated["storage"] == "ducklake"
    assert "use_statflows_downloads" not in updated
    assert (project / "update_demo" / "steps" / "downloads.py").exists() is downloads
    assert (project / "update_demo" / "steps" / "series.py").exists() is not downloads
    assert _conflicted(project) == []
