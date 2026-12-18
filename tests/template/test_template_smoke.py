"""Smoke du template : projets générés, amorcés et contrôlés de bout en bout.

Marqueur ``template``, exclu par défaut (accès réseau pour uv et pour les schémas des CRD,
Helm et kubeconform requis) : ``uv run pytest -m template``, un cas par ``-k <cas>``.

Chaque jeu de réponses est rendu dans ``build/template-smoke/<cas>`` avec le socle de
l'arbre de travail (``armature_path``), puis :

1. amorçage (``uv lock``, ``uv sync``, DAG, copies du socle, verrou méthodologique) ;
2. suite de tests du projet, exécution complète comprise ;
3. contrôles du projet : DAG à jour, catalogue cohérent (``test`` et ``cloud``), copies du
   socle et verrou à jour, contrats d'import ;
4. chart backend : dépendances, lint, rendu (valeurs par défaut, ``values-standalone`` et
   valeurs du fragment plateforme avec celles d'une instance fictive), kubeconform ;
5. site du projet en mode strict ;
6. fragment ``deploy/platform/`` conforme au contrat (``armature platform check``) et, avec
   l'exposition, bloc ``api`` à jour des paramètres (``api-fragment --check``).

Un projet sans DuckLake s'installe sans DuckDB, psycopg2 ni statflows.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List

import pytest
import yaml

from conftest import ANSWER_SETS, REPOSITORY_ROOT, helm_command, kubeconform_command, render_project, snapshot_template

pytestmark = pytest.mark.template

# Dossier des projets générés (ignoré par git), relatif à la racine du dépôt
SMOKE_ROOT = REPOSITORY_ROOT / "build" / "template-smoke"
# Chemin du socle vu depuis un projet généré
ARMATURE_PATH = "../../.."
# Catalogue des schémas des CRD, épinglé : celui des charts du dépôt, dont les schémas Argo
# suivent la version du contrôleur visée (`synchronization.mutex`, retiré des plus récents)
CRD_CATALOGS = (
    "https://raw.githubusercontent.com/datreeio/CRDs-catalog/835b0c1e8d4112dd59617930f078aceb64003adf",
)
CRD_SCHEMA_PATTERN = "/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"
# Délai d'une commande (synchronisation uv et exécution complète comprises)
TIMEOUT_SECONDS = 1800
# Instance fictive : valeur de chaque variable du contrat de projet que le fragment emploie
INSTANCE = {
    "registries.images.default": "registry.example.org/team",
    "image.tag": "1.2.3",
    "services.argo-workflows.version": "3.6",
    "s3.bucket": "instance-bucket",
    "s3.endpoint": "s3.instance.example.org",
    "s3.region": "eu-west-3",
}


def _instance_values(project: Path) -> Path:
    """Valeurs d'instance du composant, variables remplacées comme par la plateforme.

    Remplacement dans les chaînes de la structure, jamais dans le texte YAML : une valeur
    substituée reste une chaîne (``"3.6"`` n'y devient pas un nombre).
    """
    import re

    def substitute(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: substitute(item) for key, item in value.items()}
        if isinstance(value, list):
            return [substitute(item) for item in value]
        if isinstance(value, str):
            return re.sub(r"\$\{([^}]*)\}", lambda match: INSTANCE[match.group(1)], value)
        return value

    declaration = yaml.safe_load((project / "deploy" / "platform" / "project.yaml").read_text(encoding="utf-8"))
    path = project / "build" / "instance-values.yaml"
    path.parent.mkdir(exist_ok=True)
    path.write_text(yaml.safe_dump(substitute(declaration["components"]["pipeline"]["instanceValues"])), encoding="utf-8")
    return path


def _environment() -> Dict[str, str]:
    """Environnement des commandes : ni l'environnement virtuel du socle, ni ses variables de suivi."""
    variables = {
        key: value for key, value in os.environ.items()
        if key not in {"VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "PYTHONPATH"} and not key.startswith(("MLFLOW_", "KEDRO_ENV"))
    }
    variables.update({"KEDRO_DISABLE_TELEMETRY": "true", "MLFLOW_DISABLE_AGENT_HINT": "1", "PYTHONIOENCODING": "utf-8"})
    return variables


def _run(project: Path, *command: str, **extra: str) -> str:
    """Exécute une commande dans le projet et renvoie sa sortie, en échouant avec elle sinon."""
    completed = subprocess.run(
        list(command), cwd=project, env={**_environment(), **extra}, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=TIMEOUT_SECONDS, check=False,
    )
    assert completed.returncode == 0, f"{' '.join(command)}\n{completed.stdout}\n{completed.stderr}"
    return completed.stdout


@pytest.fixture(scope="module")
def smoke_source(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Instantané du template de l'arbre de travail."""
    pytest.importorskip("copier")
    if shutil.which("uv") is None:
        pytest.skip("uv requis")
    return snapshot_template(tmp_path_factory.mktemp("smoke-source"))


@pytest.mark.parametrize("case", sorted(ANSWER_SETS))
def test_generated_project_end_to_end(case: str, smoke_source: Path) -> None:
    helm, kubeconform = helm_command(), kubeconform_command()
    if helm is None or kubeconform is None:
        pytest.skip("Helm et kubeconform requis")
    project = SMOKE_ROOT / case
    shutil.rmtree(project, ignore_errors=True)
    project.parent.mkdir(parents=True, exist_ok=True)
    answers = {**ANSWER_SETS[case], "armature_path": ARMATURE_PATH}
    render_project(smoke_source, project, answers)
    namespace = answers["project_name"].replace("-", "_")
    ducklake = answers.get("storage", "ducklake") == "ducklake"
    chart = f"helm/{answers['project_name']}-pipeline"
    test_root = {f"{namespace.upper()}_TEST_ROOT": str(project / ".test-run")}

    # 1. Amorçage
    _run(project, "uv", "lock")
    _run(project, "uv", "sync", "--all-extras")
    if not ducklake:
        installed = _run(project, "uv", "pip", "freeze").lower()
        assert not [name for name in ("duckdb", "psycopg2", "statflows", "dt-ducklake-manager") if name in installed]
    _run(project, "uv", "run", "kedro", namespace, "render-argo")
    _run(project, "uv", "run", "armature", "chart", "sync", chart)
    _run(project, "uv", "run", "kedro", namespace, "methodology", "lock")

    # 2. Suite du projet, exécution complète comprise
    _run(project, "uv", "run", "pytest")

    # 3. Contrôles du projet
    assert "up to date" in _run(project, "uv", "run", "kedro", namespace, "render-argo", "--check")
    for environment in ("test", "cloud"):
        _run(project, "uv", "run", "kedro", namespace, "config-check", "-e", environment, **test_root)
    _run(project, "uv", "run", "armature", "chart", "sync", "--check", chart)
    _run(project, "uv", "run", "kedro", namespace, "methodology", "check")
    _run(project, "uv", "run", "lint-imports")

    # 4. Chart backend (chemins relatifs : Helm peut tourner sous WSL)
    _run(project, *helm, "dependency", "build", chart)
    _run(project, *helm, "lint", chart)
    rendered: List[str] = []
    instance = _instance_values(project).relative_to(project).as_posix()
    for preset, values in (("default", []), ("standalone", ["-f", f"{chart}/values-standalone.yaml"]),
                           ("platform", ["-f", "deploy/platform/values/cloud.yaml", "-f", instance])):
        output = _run(project, *helm, "template", answers["project_name"], chart, "--namespace", "example", *values)
        assert "kind: WorkflowTemplate" in output and "kind: CronWorkflow" in output
        path = project / "build" / f"rendered-{preset}.yaml"
        path.parent.mkdir(exist_ok=True)
        path.write_text(output, encoding="utf-8")
        rendered.append(path.relative_to(project).as_posix())
    entry_points = [entry["name"] for entry in answers["entry_points"]]
    platform_render = (project / rendered[-1]).read_text(encoding="utf-8")
    assert all(f"name: {answers['project_name']}-{name}" in platform_render for name in entry_points)
    assert ("postgres" in platform_render.lower()) is ducklake
    # Image, bucket et point d'accès de l'instance, jamais ceux du template
    assert "registry.example.org/team/" in platform_render and "instance-bucket" in platform_render
    assert "example-bucket" not in platform_render and "s3.example.org" not in platform_render
    locations = [option for catalog in CRD_CATALOGS for option in ("-schema-location", catalog + CRD_SCHEMA_PATTERN)]
    _run(project, *kubeconform, "-strict", "-summary", "-schema-location", "default", *locations, *rendered)

    # 6. Fragment plateforme : contrat, et bloc d'exposition à jour des paramètres
    _run(project, "uv", "run", "armature", "platform", "check")
    if answers.get("api_exposure", False):
        assert "Up to date" in _run(project, "uv", "run", "kedro", namespace, "api-fragment", "--check")

    # 5. Site du projet (kedro-viz compris), mode strict
    _run(project, "uv", "run", "armature", "docs", "build")
    site = project / "site"
    assert (site / "index.html").is_file() and (site / "pipeline" / "index.html").is_file()
    assert (site / "armature" / "schedules" / "index.html").is_file()
