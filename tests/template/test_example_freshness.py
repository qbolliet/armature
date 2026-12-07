"""L'exemple ``examples/forecast-toy`` est le rendu exact du template courant.

Le template est rendu avec les réponses enregistrées par l'exemple, puis comparé fichier à
fichier (fins de ligne normalisées). L'exemple n'a en plus que les fichiers produits par
l'amorçage (verrou uv, DAG rendu, copies du socle dans le chart, verrou méthodologique).
Avec ``UPDATE_EXAMPLE=1``, l'exemple est réécrit depuis le rendu, comme les sorties de
référence avec ``UPDATE_GOLDEN`` : relancer ensuite les commandes d'amorçage qui
s'appliquent.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Dict, Set

import pytest
import yaml

from conftest import REPOSITORY_ROOT, render_project

pytest.importorskip("copier")

EXAMPLE = REPOSITORY_ROOT / "examples" / "forecast-toy"
ANSWERS_FILE = ".copier-answers.yml"
# Fichiers produits par l'amorçage, absents du rendu du template
BOOTSTRAP_ARTIFACTS = {
    "uv.lock",
    "helm/forecast-toy-pipeline/files/dag-cloud.yaml",
    "helm/forecast-toy-pipeline/files/armature/preflight.py",
    "helm/forecast-toy-pipeline/values.schema.json",
    "forecast_toy/methodology.lock",
}
# Clés de l'en-tête des réponses propres à la génération (source et commit du template)
GENERATION_KEYS = ("_commit", "_src_path")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _without_generation_keys(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.startswith(GENERATION_KEYS))


def _example_files() -> Set[str]:
    """Fichiers versionnés ou à versionner de l'exemple (ses exclusions git respectées)."""
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", "."],
        cwd=EXAMPLE, capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout.splitlines()
    return {name for name in listed if (EXAMPLE / name).is_file()}


@pytest.fixture(scope="module")
def regenerated(template_source: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Rendu du template avec les réponses de l'exemple."""
    recorded = yaml.safe_load(_read(EXAMPLE / ANSWERS_FILE))
    answers = {key: value for key, value in recorded.items() if not key.startswith("_")}
    return render_project(template_source, tmp_path_factory.mktemp("example") / "forecast-toy", answers)


def _rendered_files(root: Path) -> Dict[str, Path]:
    return {
        path.relative_to(root).as_posix(): path for path in root.rglob("*")
        if path.is_file() and ".git" not in path.relative_to(root).parts
    }


def test_the_example_is_the_rendering_of_the_template(regenerated: Path) -> None:
    rendered = _rendered_files(regenerated)
    if os.environ.get("UPDATE_EXAMPLE") == "1":
        header = [line for line in _read(EXAMPLE / ANSWERS_FILE).splitlines() if line.startswith(GENERATION_KEYS)]
        for name, path in rendered.items():
            target = EXAMPLE / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if name == ANSWERS_FILE:
                # En-tête de génération de l'exemple conservé : le diff ne montre que les réponses
                lines = _read(path).splitlines()
                body = [line for line in lines if not line.startswith(GENERATION_KEYS)]
                target.write_text("\n".join([body[0], *header, *body[1:]]) + "\n", encoding="utf-8")
            else:
                shutil.copyfile(path, target)
        for name in _example_files() - set(rendered) - BOOTSTRAP_ARTIFACTS:
            (EXAMPLE / name).unlink()
    stale = []
    for name, path in sorted(rendered.items()):
        target = EXAMPLE / name
        if not target.is_file():
            stale.append(f"absent : {name}")
            continue
        expected, actual = _read(path), _read(target)
        if name == ANSWERS_FILE:
            expected, actual = _without_generation_keys(expected), _without_generation_keys(actual)
        if expected != actual:
            stale.append(f"différent : {name}")
    extra = sorted(_example_files() - set(rendered) - BOOTSTRAP_ARTIFACTS)
    stale.extend(f"en trop : {name}" for name in extra)
    assert not stale, "Exemple à régénérer (UPDATE_EXAMPLE=1 uv run pytest tests/template/test_example_freshness.py) :\n" + "\n".join(stale)


def test_the_bootstrap_artifacts_are_present() -> None:
    missing = sorted(name for name in BOOTSTRAP_ARTIFACTS if not (EXAMPLE / name).is_file())
    assert not missing, f"Amorçage de l'exemple incomplet : {missing}"
