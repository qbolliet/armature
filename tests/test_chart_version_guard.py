"""Garde de version des charts publiés : le bloc ``run`` des workflows, exécuté tel quel.

Publier depuis une étiquette exige que la version de chaque chart soit celle de
l'étiquette, préfixe ôté. Le bloc est extrait du YAML puis lancé par ``bash`` sur des charts
fictifs : c'est le texte exécuté par GitHub Actions qui est éprouvé, non une copie.
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
STEP_NAME = "Version des charts"
# Job de publication de chaque workflow
JOBS = {"reusable-helm.yml": "charts", "charts.yml": "publish"}

BASH = shutil.which("bash")


def _steps(workflow: str) -> List[Dict[str, Any]]:
    """Étapes du job de publication d'un workflow."""
    document = yaml.safe_load((ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8"))
    return document["jobs"][JOBS[workflow]]["steps"]


def _guard(workflow: str) -> Dict[str, Any]:
    """Étape de contrôle des versions d'un workflow."""
    (step,) = [step for step in _steps(workflow) if step.get("name") == STEP_NAME]
    return step


def _chart(folder: Path, name: str, version: str) -> str:
    """Écrit un chart fictif, dépendance d'une autre version comprise ; renvoie son chemin."""
    chart = folder / "helm" / name
    chart.mkdir(parents=True)
    (chart / "Chart.yaml").write_text(
        f"apiVersion: v2\nname: {name}\n{version}\nappVersion: \"9.9.9\"\n"
        "dependencies:\n  - name: library\n    version: 0.0.1\n    repository: file://../library\n",
        encoding="utf-8", newline="\n",
    )
    return f"helm/{name}"


def _run(folder: Path, charts: List[str], ref: str, *, ref_type: str = "tag", prefix: str = "v") -> subprocess.CompletedProcess:
    """Lance le bloc du workflow réutilisable comme GitHub Actions (``bash -e``)."""
    variables = {"CHARTS": " ".join(charts), "TAG_PREFIX": prefix, "GITHUB_REF_TYPE": ref_type, "GITHUB_REF_NAME": ref}
    # Variables posées par le script : le bash de WSL, sous Windows, n'hérite pas de l'environnement
    exports = "".join(f"export {name}={shlex.quote(value)}\n" for name, value in variables.items())
    (folder / "guard.sh").write_text(exports + _guard("reusable-helm.yml")["run"], encoding="utf-8", newline="\n")
    return subprocess.run(
        [BASH, "-e", "guard.sh"], cwd=folder, capture_output=True, text=True, encoding="utf-8", check=False, timeout=60
    )


def test_both_workflows_run_the_same_check() -> None:
    assert _guard("charts.yml")["run"] == _guard("reusable-helm.yml")["run"]
    assert _guard("charts.yml")["env"] == {"CHARTS": "helm/armature-pipeline", "TAG_PREFIX": "v"}
    assert _guard("reusable-helm.yml")["env"] == {"TAG_PREFIX": "${{ inputs.tag-prefix }}"}


@pytest.mark.parametrize("workflow", JOBS)
def test_the_check_comes_before_the_packaging(workflow: str) -> None:
    steps = _steps(workflow)
    (packaging,) = [index for index, step in enumerate(steps) if "helm package" in step.get("run", "")]
    assert steps.index(_guard(workflow)) < packaging
    # Même condition que la publication : un simple rendu n'est jamais bloqué
    assert _guard(workflow).get("if") == steps[packaging].get("if")


def test_the_prefix_is_an_optional_input() -> None:
    document = yaml.safe_load((ROOT / ".github" / "workflows" / "reusable-helm.yml").read_text(encoding="utf-8"))
    # PyYAML lit la clé `on` comme le booléen vrai (YAML 1.1)
    declared = document[True]["workflow_call"]["inputs"]["tag-prefix"]
    assert (declared["type"], declared["default"], declared.get("required", False)) == ("string", "", False)


@pytest.mark.skipif(BASH is None, reason="bash absent")
class TestGuard:
    """Comportement du bloc sur des charts fictifs."""

    @pytest.mark.parametrize(
        ("version", "ref", "prefix"),
        [
            ("version: 1.2.3", "v1.2.3", "v"),
            ("version: 1.2.3", "1.2.3", ""),
            ('version: "1.2.3"  # x-release-please-version', "v1.2.3", "v"),
            ("version: '1.2.3-rc.1'", "chart-1.2.3-rc.1", "chart-"),
        ],
    )
    def test_a_matching_version_passes(self, tmp_path: Path, version: str, ref: str, prefix: str) -> None:
        completed = _run(tmp_path, [_chart(tmp_path, "a", version)], ref, prefix=prefix)
        assert (completed.returncode, completed.stdout) == (0, ""), completed.stdout + completed.stderr

    def test_a_different_version_fails_with_both_versions(self, tmp_path: Path) -> None:
        completed = _run(tmp_path, [_chart(tmp_path, "a", "version: 1.2.2")], "v1.2.3")
        assert completed.returncode == 1
        assert "helm/a : version lue 1.2.2, version attendue 1.2.3 (étiquette v1.2.3)" in completed.stdout

    def test_one_different_chart_out_of_two_fails_and_is_the_only_one_named(self, tmp_path: Path) -> None:
        charts = [_chart(tmp_path, "good", "version: 1.2.3"), _chart(tmp_path, "late", "version: 1.1.0")]
        for order in (charts, charts[::-1]):
            completed = _run(tmp_path, order, "v1.2.3")
            assert completed.returncode == 1
            assert "helm/late : version lue 1.1.0, version attendue 1.2.3" in completed.stdout
            assert "helm/good" not in completed.stdout

    def test_a_missing_version_fails(self, tmp_path: Path) -> None:
        completed = _run(tmp_path, [_chart(tmp_path, "a", "type: application")], "v1.2.3")
        assert completed.returncode == 1 and "version lue absente" in completed.stdout

    def test_a_publication_without_tag_skips_the_check_and_says_so(self, tmp_path: Path) -> None:
        completed = _run(tmp_path, [_chart(tmp_path, "a", "version: 0.0.1")], "main", ref_type="branch")
        assert completed.returncode == 0
        assert "Publication sans étiquette (référence main) : version des charts non contrôlée" in completed.stdout
