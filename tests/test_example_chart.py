"""Chart d'exemple ``helm/tests/example`` : backend minimal d'un projet sur la bibliothèque.

Le chart est versionné dans le dépôt : la CI le rend sans cluster et valide ses manifestes
(kubeconform), comme le ferait la CI d'un projet. Ces tests vérifient qu'il reste en
accord avec le socle : DAG identique à la référence du rendu Argo jouet, fichiers du socle
synchronisés, versions alignées sur la bibliothèque, rendu complet quand Helm est présent.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from armature.deploy.chart import stale_files
from conftest import helm_command

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "helm" / "armature-pipeline"
EXAMPLE = ROOT / "helm" / "tests" / "example"
TOY_DAG = Path(__file__).resolve().parent / "deploy" / "golden" / "toy" / "dag-toy.yaml"


def _chart(path: Path) -> dict:
    return yaml.safe_load((path / "Chart.yaml").read_text(encoding="utf-8"))


def test_the_example_dag_is_the_toy_rendering_reference() -> None:
    """Le DAG lu par le chart est la sortie de référence de ``render-argo`` sur le projet jouet."""
    values = yaml.safe_load((EXAMPLE / "values.yaml").read_text(encoding="utf-8"))
    dag = EXAMPLE / "files" / f"dag-{values['kedroEnv']}.yaml"
    assert dag.read_bytes() == TOY_DAG.read_bytes()


def test_the_example_carries_the_current_armature_files() -> None:
    """Script de pré-vol et schéma de valeurs à jour (``armature chart sync --check``)."""
    assert stale_files(EXAMPLE) == []


def test_the_example_depends_on_the_library_of_the_repository() -> None:
    """La dépendance vise la bibliothèque du dépôt, à la version du paquet."""
    library = _chart(LIBRARY)
    (dependency,) = _chart(EXAMPLE)["dependencies"]
    assert dependency["name"] == library["name"] == "armature-pipeline"
    assert dependency["version"] == library["version"]
    assert (EXAMPLE / dependency["repository"].removeprefix("file://")).resolve() == LIBRARY.resolve()


HELM = helm_command()


@pytest.mark.skipif(HELM is None, reason="Helm absent")
def test_the_example_renders_without_cluster(tmp_path: Path) -> None:
    """Rendu complet sans accès au cluster, bibliothèque placée en dossier sous ``charts/``."""
    chart = tmp_path / "example"
    shutil.copytree(EXAMPLE, chart, ignore=shutil.ignore_patterns("charts", "Chart.lock"))
    shutil.copytree(LIBRARY, chart / "charts" / LIBRARY.name)
    completed = subprocess.run(
        [*HELM, "template", "example", "example", "--namespace", "example"],
        cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", check=False,
    )
    assert completed.returncode == 0, completed.stderr
    kinds = sorted(document["kind"] for document in yaml.safe_load_all(completed.stdout) if document)
    assert kinds == [
        "ConfigMap", "CronWorkflow", "CronWorkflow", "Pod", "Role", "RoleBinding", "ServiceAccount",
        "WorkflowTemplate",
    ]
