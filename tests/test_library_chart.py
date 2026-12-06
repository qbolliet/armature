"""Bibliothèque Helm ``armature-pipeline`` incluse par un chart de projet jouet.

Le chart jouet n'a aucun nom de domaine : il déclare la bibliothèque (placée en dossier
sous ``charts/``), lit le DAG jouet de ``deploy/golden/toy`` et appelle chaque template
nommé par un gabarit d'une ligne. Les tests couvrent les valeurs requises, le rendu sans
cluster (découverte désactivée) et les annotations de hook du pré-vol (Helm et ArgoCD).
Ils sont ignorés sans Helm (``HELM_BIN``, ``helm`` sur le PATH ou ``wsl -e helm``).
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
import yaml

from armature.deploy.chart import sync_chart

ROOT = Path(__file__).resolve().parents[2]
LIBRARY = ROOT / "helm" / "armature-pipeline"
TOY_DAG = Path(__file__).resolve().parent / "deploy" / "golden" / "toy" / "dag-toy.yaml"
CHART_NAME = "toy-pipeline"

# Gabarits d'une ligne du chart jouet : template nommé → lecture du DAG
TEMPLATES = {
    "workflowtemplate.yaml": "workflowtemplate",
    "cronworkflows.yaml": "cronworkflows",
    "serviceaccount.yaml": "serviceaccount",
    "secrets.yaml": "secrets",
    "tests/preflight.yaml": "preflight",
}
# Templates qui reçoivent le DAG
WITH_DAG = {"workflowtemplate", "cronworkflows"}
# Valeurs minimales d'un projet (noms neutres)
VALUES: Dict[str, Any] = {
    "kedroEnv": "toy",
    "labelPrefix": "toy.example.org",
    "image": {"repository": "registry.example.org/toy"},
    "workflow": {"name": "toy-pipeline", "command": ["python", "-m", "toy"]},
    "serviceAccount": {"create": True, "name": "toy-workflow"},
    "argo": {"version": "3.6"},
    "postgres": {"existingSecret": "toy-postgres"},
}


# Fonction de résolution de la commande helm
def _helm_command() -> Optional[List[str]]:
    """Return the command running Helm (``HELM_BIN``, PATH, then WSL), ``None`` without Helm."""
    candidates = []
    if os.environ.get("HELM_BIN"):
        candidates.append(shlex.split(os.environ["HELM_BIN"], posix=os.name != "nt"))
    if shutil.which("helm"):
        candidates.append([shutil.which("helm")])
    if shutil.which("wsl"):
        candidates.append(["wsl", "-e", "helm"])
    for candidate in candidates:
        try:
            completed = subprocess.run([*candidate, "version", "--short"], capture_output=True, timeout=120, check=False)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if completed.returncode == 0:
            return candidate
    return None


HELM = _helm_command()
pytestmark = pytest.mark.skipif(HELM is None, reason="Helm absent")


@pytest.fixture(scope="module")
def tree(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Dossier temporaire du chart jouet, bibliothèque et fichiers du socle compris."""
    folder = tmp_path_factory.mktemp("helm")
    chart = folder / CHART_NAME
    (chart / "templates" / "tests").mkdir(parents=True)
    (chart / "files").mkdir()
    (chart / "Chart.yaml").write_text(
        "apiVersion: v2\n"
        f"name: {CHART_NAME}\n"
        "version: 0.1.0\n"
        'appVersion: "1.0.0"\n'
        "dependencies:\n"
        "  - name: armature-pipeline\n"
        "    version: 0.1.0\n"
        "    repository: file://../armature-pipeline\n",
        encoding="utf-8",
    )
    (chart / "values.yaml").write_text(yaml.safe_dump(VALUES), encoding="utf-8")
    shutil.copyfile(TOY_DAG, chart / "files" / "dag-toy.yaml")
    for path, name in TEMPLATES.items():
        dag = ' "dag" (.Files.Get (printf "files/dag-%s.yaml" .Values.kedroEnv))' if name in WITH_DAG else ""
        (chart / "templates" / path).write_text(
            f'{{{{- include "armature-pipeline.{name}" (dict "root" $ "values" .Values{dag}) }}}}\n', encoding="utf-8"
        )
    shutil.copytree(LIBRARY, chart / "charts" / LIBRARY.name)
    sync_chart(chart)
    return folder


def _template(tree: Path, *options: str) -> subprocess.CompletedProcess:
    """Rend le chart jouet (release ``toy``, namespace ``toy``)."""
    return subprocess.run(
        [*HELM, "template", "toy", CHART_NAME, "--namespace", "toy", *options],
        cwd=tree, capture_output=True, text=True, encoding="utf-8", check=False,
    )


def _resources(tree: Path, *options: str) -> Dict[str, Dict[str, Any]]:
    """Ressources rendues, indexées par ``<kind>/<name>``."""
    completed = _template(tree, *options)
    assert completed.returncode == 0, completed.stderr
    documents = [document for document in yaml.safe_load_all(completed.stdout) if document]
    return {f"{document['kind']}/{document['metadata']['name']}": document for document in documents}


def test_toy_chart_renders_without_cluster(tree: Path) -> None:
    """Rendu complet sans accès au cluster, noms et labels issus des valeurs du projet."""
    resources = _resources(tree)
    assert set(resources) == {
        "WorkflowTemplate/toy-pipeline",
        "CronWorkflow/toy-pipeline-daily",
        "CronWorkflow/toy-pipeline-weekly",
        "ServiceAccount/toy-workflow",
        "Role/toy-workflow-executor",
        "RoleBinding/toy-workflow-executor",
        "ConfigMap/toy-pipeline-preflight",
        "Pod/toy-pipeline-preflight",
    }
    template = resources["WorkflowTemplate/toy-pipeline"]
    labels = template["metadata"]["labels"]
    assert labels["app.kubernetes.io/name"] == CHART_NAME and labels["helm.sh/chart"] == f"{CHART_NAME}-0.1.0"
    assert labels["app.kubernetes.io/version"] == "1.0.0"
    assert template["metadata"]["annotations"]["toy.example.org/kedro-env"] == "toy"
    daily = resources["CronWorkflow/toy-pipeline-daily"]
    assert daily["spec"]["workflowMetadata"]["labels"]["toy.example.org/entry-point"] == "daily"
    # Contrôleur 3.6 : liste de planifications
    assert daily["spec"]["schedules"] == ["15 1 * * *"]


def test_neutral_defaults_name_nothing(tree: Path) -> None:
    """Aucun nom absent des valeurs du projet n'apparaît dans le rendu (défauts neutres)."""
    rendered = _template(tree).stdout
    for word in ("trade", "onyxia", "comtrade"):
        assert word not in rendered.lower()


@pytest.mark.parametrize(
    "option, message",
    [
        ("workflow.name=", "workflow.name"),
        ("image.repository=", "image.repository"),
        ("serviceAccount.name=", "serviceAccount.name"),
        ("labelPrefix=", "labelPrefix"),
        ("argo.version=", "argo.version"),
        ("postgres.existingSecret=", "postgres.existingSecret"),
        ("kedroEnv=other", "files/dag-other.yaml"),
    ],
)
def test_required_values_fail_explicitly(tree: Path, option: str, message: str) -> None:
    """Une valeur requise absente fait échouer le rendu avec un message qui la nomme (celui
    du gabarit, ou celui du schéma, qui la désigne par son chemin JSON)."""
    completed = _template(tree, "--set", option)
    pointer = "/" + message.replace(".", "/")
    assert completed.returncode != 0 and (message in completed.stderr or pointer in completed.stderr), completed.stderr


def test_missing_preflight_copy_is_explained(tree: Path, tmp_path: Path) -> None:
    """Sans copie du script de pré-vol, le rendu invite à lancer ``armature chart sync``."""
    copy = tmp_path / "helm"
    shutil.copytree(tree, copy)
    (copy / CHART_NAME / "files" / "armature" / "preflight.py").unlink()
    completed = _template(copy)
    assert completed.returncode != 0 and "armature chart sync" in completed.stderr


def test_preflight_carries_helm_and_argocd_hooks(tree: Path) -> None:
    """Le pré-vol est un test Helm et un hook PreSync d'ArgoCD (ConfigMap rangée avant)."""
    resources = _resources(tree)
    pod = resources["Pod/toy-pipeline-preflight"]["metadata"]["annotations"]
    config_map = resources["ConfigMap/toy-pipeline-preflight"]["metadata"]["annotations"]
    for annotations in (pod, config_map):
        assert annotations["helm.sh/hook"] == "test"
        assert annotations["argocd.argoproj.io/hook"] == "PreSync"
        assert annotations["argocd.argoproj.io/hook-delete-policy"] == "BeforeHookCreation,HookSucceeded"
    assert config_map["argocd.argoproj.io/sync-wave"] == "-1"


def test_schema_validates_project_values(tree: Path) -> None:
    """Le schéma copié dans le chart refuse une valeur mal typée."""
    completed = _template(tree, "--set", "workflow.parallelism=0")
    assert completed.returncode != 0 and "parallelism" in completed.stderr


def test_library_templates_use_lookup_only_behind_discovery() -> None:
    """``lookup`` n'apparaît que dans des blocs ``discovery.enabled``, jamais ``randAlphaNum``."""
    for path in (LIBRARY / "templates").glob("*.tpl"):
        lines = path.read_text(encoding="utf-8").splitlines()
        assert not any("randAlphaNum" in line for line in lines), path.name
        for number, line in enumerate(lines):
            if "lookup " in line and not line.lstrip().startswith("{{/*"):
                guard = "\n".join(lines[max(0, number - 3):number])
                assert "discovery.enabled" in guard, f"{path.name}:{number + 1}"
