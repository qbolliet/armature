"""Rendu du template copier, sans réseau ni amorçage.

Chaque jeu de réponses du smoke est rendu depuis un instantané du template de l'arbre de
travail. Le projet généré ne contient que le backend (aucun frontend, aucune page générique
du site) : YAML et TOML se lisent, le Python compile, et les fichiers propres à DuckLake, aux
téléchargements ou au lecteur du service n'apparaissent qu'avec leur réponse. Les
validateurs refusent un nom de paquet, un cron ou une combinaison de briques invalide.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any, Dict

import pytest
import yaml

from conftest import ANSWER_SETS, render_project

pytest.importorskip("copier")

# Pages de `docs/` du projet généré : les seules modifiables par le projet
PROJECT_PAGES = {"index.md", "methodology.md", "operations.md"}


class _MkdocsLoader(yaml.SafeLoader):
    """Chargeur sûr qui lit sans les résoudre les étiquettes `!!python/…` de mkdocs."""


_MkdocsLoader.add_multi_constructor("tag:yaml.org,2002:python/", lambda loader, suffix, node: suffix)


@pytest.fixture(scope="module", params=sorted(ANSWER_SETS))
def rendered(request: pytest.FixtureRequest, template_source: Path, tmp_path_factory: pytest.TempPathFactory):
    """Projet rendu pour un jeu de réponses : (réponses, dossier, paquet)."""
    answers: Dict[str, Any] = ANSWER_SETS[request.param]
    project = render_project(template_source, tmp_path_factory.mktemp(request.param) / "project", answers)
    package = answers["project_name"].replace("-", "_")
    return answers, project, package


def _files(project: Path):
    return [path for path in project.rglob("*") if path.is_file() and ".git" not in path.relative_to(project).parts]


def test_only_the_backend_is_generated(rendered) -> None:
    answers, project, _ = rendered
    charts = sorted(path.name for path in (project / "helm").iterdir())
    assert charts == [f"{answers['project_name']}-pipeline"]
    assert not any(part in {"frontend", "dashboard", "app"} for path in _files(project)
                   for part in path.relative_to(project).parts[:-1])
    # Pages génériques injectées par le plugin du site, jamais écrites dans `docs/`
    assert {path.name for path in (project / "docs").rglob("*")} == PROJECT_PAGES
    assert '"armature:"' in (project / "mkdocs.yml").read_text(encoding="utf-8")


def test_generated_files_parse(rendered) -> None:
    _, project, _ = rendered
    for path in _files(project):
        relative = path.relative_to(project).as_posix()
        if path.suffix == ".py":
            compile(path.read_text(encoding="utf-8"), relative, "exec")
        elif path.suffix in {".yml", ".yaml"} and "/templates/" not in f"/{relative}":
            list(yaml.load_all(path.read_text(encoding="utf-8"), Loader=_MkdocsLoader))
        elif path.suffix == ".toml":
            tomllib.loads(path.read_text(encoding="utf-8"))
        # Aucune expression Jinja laissée par le rendu hors des gabarits Helm et des workflows
        if "/templates/" not in f"/{relative}" and not relative.startswith(".github/"):
            text = path.read_text(encoding="utf-8")
            assert "{%" not in text and "{{ " not in text, relative


def test_optional_files_follow_the_answers(rendered) -> None:
    answers, project, package = rendered
    downloads = answers.get("downloads", False)
    ducklake = answers.get("storage", "ducklake") == "ducklake"
    assert (project / package / "steps" / "downloads.py").exists() is downloads
    assert (project / package / "steps" / "series.py").exists() is not downloads
    assert (project / "tests" / "fakes.py").exists() is downloads
    catalog = yaml.safe_load((project / "config" / "base" / "catalog.yml").read_text(encoding="utf-8"))
    assert ("clients.series" in catalog) is downloads and ("state.series" in catalog) is not downloads
    secrets = (project / "deploy" / "platform" / "external-secrets.yaml").read_text(encoding="utf-8")
    assert ("-api-credentials" in secrets) is downloads and ("-postgres-credentials" in secrets) is ducklake
    # Briques DuckLake : bases, rôles, publication de service et maintenance
    for path in ("deploy/platform/databases.yaml", "deploy/platform/roles.yaml", f"{package}/pipelines/serving/nodes.py",
                 "config/base/parameters_serving.yml", "config/base/parameters_maintenance.yml"):
        assert (project / path).exists() is ducklake, path
    assert (project / package / "files.py").exists() is not ducklake
    if ducklake:
        roles = (project / "deploy" / "platform" / "roles.yaml").read_text(encoding="utf-8")
        assert ("_reader" in roles) is answers.get("serving_reader", False)


def test_the_dependencies_follow_the_answers(rendered) -> None:
    answers, project, _ = rendered
    pyproject = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["requires-python"] == ">=3.13,<3.14"
    expected = {"mlflow", "reports"}
    if answers.get("storage", "ducklake") == "ducklake":
        expected.add("ducklake")
    if answers.get("downloads", False):
        expected.add("downloads")
    requirement = pyproject["project"]["dependencies"][0]
    assert set(requirement.removeprefix("armature[").removesuffix("]").split(",")) == expected
    # Sources git : seulement celles des paquets demandés
    sources = set(pyproject["tool"]["uv"]["sources"])
    assert sources == {"armature"} | ({"dt-ducklake-manager"} if "ducklake" in expected else set()) | (
        {"statflows"} if "downloads" in expected else set())


def test_a_project_without_ducklake_never_mentions_it(rendered) -> None:
    answers, project, _ = rendered
    if answers.get("storage", "ducklake") == "ducklake":
        pytest.skip("projet avec DuckLake")
    mentions = [
        f"{path.relative_to(project).as_posix()}: {line.strip()}"
        for path in _files(project) for line in path.read_text(encoding="utf-8").splitlines()
        if re.search("ducklake|duckdb|postgres|psycopg|serving|maintenance", line, re.IGNORECASE)
    ]
    # Seule mention admise : la valeur du chart qui désactive le pré-vol PostgreSQL
    chart = f"helm/{answers['project_name']}-pipeline/values.yaml"
    assert [mention for mention in mentions if not mention.startswith(chart)] == []
    # Kedro rend absolues les clés `path` relatives du catalogue : un préfixe S3 y serait perdu
    catalog = yaml.safe_load((project / "config" / "base" / "catalog.yml").read_text(encoding="utf-8"))
    assert not [name for name, entry in catalog.items() if {"path", "filepath", "filename"} & set(entry)]
    values = yaml.safe_load((project / chart).read_text(encoding="utf-8"))
    assert values["ducklake"] == {"enabled": False} and "postgres" not in values


def test_entry_points_become_cadences(rendered) -> None:
    answers, project, package = rendered
    argo = yaml.safe_load((project / "config" / "base" / "argo.yml").read_text(encoding="utf-8"))
    expected = {entry["name"]: {"tag": f"cadence.{entry['name']}", "schedule": entry["cron"]}
                for entry in answers["entry_points"]}
    assert argo["workflow"]["entry_points"] == expected
    tags = (project / package / "pipelines" / "tags.py").read_text(encoding="utf-8")
    assert all(f'"{name}"' in tags for name in expected)


def test_answers_are_recorded_for_updates(rendered) -> None:
    answers, project, _ = rendered
    recorded = yaml.safe_load((project / ".copier-answers.yml").read_text(encoding="utf-8"))
    assert recorded["project_name"] == answers["project_name"] and "_commit" in recorded


@pytest.mark.parametrize(
    ("answers", "message"),
    [
        ({"package_name": "class"}, "package_name"),
        ({"package_name": "Example"}, "package_name"),
        ({"project_name": "Bad_Name"}, "project_name"),
        ({"resource_prefix": "x" * 41}, "resource_prefix"),
        ({"entry_points": [{"name": "monthly", "cron": "0 25 * * *"}]}, "entry_points"),
        ({"entry_points": [{"name": "monthly", "cron": "0 6 * *"}]}, "entry_points"),
        ({"entry_points": [{"name": "monthly", "cron": "*/0 6 * * *"}]}, "entry_points"),
        ({"entry_points": [{"name": "a", "cron": "0 6 * * *"}, {"name": "a", "cron": "0 7 * * *"}]}, "entry_points"),
        ({"entry_points": []}, "entry_points"),
        # Téléchargements et catalogue de service n'existent qu'avec DuckLake
        ({"storage": "none", "downloads": True}, "downloads"),
        ({"storage": "none", "serving_reader": True}, "serving_reader"),
    ],
)
def test_validators_refuse_invalid_answers(template_source: Path, tmp_path: Path, answers: Dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=f"question '{message}'"):
        render_project(template_source, tmp_path / "project", answers)


@pytest.mark.parametrize("answers", [{"storage": "parquet"}, {"python_version": "3.14"}])
def test_an_unknown_choice_is_refused(template_source: Path, tmp_path: Path, answers: Dict[str, Any]) -> None:
    (name,) = answers
    with pytest.raises(ValueError, match=f"Invalid choice for '{name}'"):
        render_project(template_source, tmp_path / "project", answers)


def test_validators_accept_cron_ranges_steps_and_lists(template_source: Path, tmp_path: Path) -> None:
    entry_points = [{"name": "weekly", "cron": "*/15 6-18 * 1,4,7,10 1-5"}]
    project = render_project(template_source, tmp_path / "project", {"entry_points": entry_points})
    assert "*/15 6-18 * 1,4,7,10 1-5" in (project / "config" / "base" / "argo.yml").read_text(encoding="utf-8")
