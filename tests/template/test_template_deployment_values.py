"""Bucket et point d'accès S3 posés au déploiement, jamais dans une empreinte.

Une même image se déploie sur toute instance : la configuration du projet généré lit le
bucket (``S3_BUCKET``) et le point d'accès (``AWS_S3_ENDPOINT``) dans l'environnement des
pods, par le résolveur ``<namespace>.env``, la réponse copier servant de valeur par défaut.
Changer d'instance ne doit alors recalculer aucune unité : les paramètres d'où viennent les
empreintes de fraîcheur (modèle, horizon, validation, simulation) ne dépendent ni du bucket
ni du point d'accès, et le namespace Kubernetes n'atteint jamais la configuration.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

import pytest
import yaml

from conftest import ANSWER_SETS, render_project

pytest.importorskip("copier")
# Réglages d'un projet (`project_settings`) : fournis par l'extra `mlflow`
pytest.importorskip("kedro_mlflow")

# Deux instances fictives : bucket et point d'accès différents
INSTANCES = (
    {"S3_BUCKET": "bucket-one", "AWS_S3_ENDPOINT": "s3.one.example.org"},
    {"S3_BUCKET": "bucket-two", "AWS_S3_ENDPOINT": "s3.two.example.org"},
)


@pytest.fixture(scope="module", params=["monthly", "files"])
def project(request: pytest.FixtureRequest, template_source: Path, tmp_path_factory: pytest.TempPathFactory):
    """Projet rendu (avec et sans DuckLake) et son namespace."""
    answers = ANSWER_SETS[request.param]
    folder = render_project(template_source, tmp_path_factory.mktemp(request.param) / "project", answers)
    return folder, answers["project_name"].replace("-", "_")


def _configuration(folder: Path, namespace: str, environ: Dict[str, str], monkeypatch: pytest.MonkeyPatch) -> Dict[str, Any]:
    """Paramètres et credentials de l'environnement `cloud`, lus comme dans un pod."""
    from armature.kedro.settings import project_settings

    for name in ("S3_BUCKET", "AWS_S3_ENDPOINT"):
        monkeypatch.delenv(name, raising=False)
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    settings = project_settings(namespace, test_root_env=f"{namespace.upper()}_TEST_ROOT", conf_source="config")
    loader = settings.config_loader_class(conf_source=str(folder / "config"), env="cloud", **settings.config_loader_args)
    return {"parameters": loader["parameters"], "credentials": loader["credentials"]}


def test_bucket_and_endpoint_come_from_the_pods(project, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, namespace = project
    defaults = _configuration(folder, namespace, {}, monkeypatch)
    first = _configuration(folder, namespace, INSTANCES[0], monkeypatch)
    # Réponses copier par défaut, valeurs de l'instance au déploiement
    assert defaults["parameters"]["forecasts"]["LOCATION"]["bucket"] == "example-bucket"
    assert defaults["credentials"]["s3"]["endpoint"] == "s3.example.org"
    assert first["parameters"]["forecasts"]["LOCATION"]["bucket"] == "bucket-one"
    assert first["parameters"]["forecasts"]["REGISTRY"]["BUCKET"] == "bucket-one"
    assert first["credentials"]["s3"]["endpoint"] == "s3.one.example.org"
    # Le catalogue répète les emplacements des paramètres
    catalog = yaml.safe_load((folder / "config" / "base" / "catalog.yml").read_text(encoding="utf-8"))
    assert f"${{{namespace}.env:S3_BUCKET,example-bucket}}" in str(catalog["state.forecasts"]["bucket"])


def test_fingerprints_ignore_the_instance(project, monkeypatch: pytest.MonkeyPatch) -> None:
    from armature.freshness import fingerprint

    folder, namespace = project
    inputs = []
    for environ in INSTANCES:
        parameters = _configuration(folder, namespace, environ, monkeypatch)["parameters"]
        forecasts, series = parameters["forecasts"], parameters["series"]
        # Paramètres d'où le projet tire ses empreintes (nœuds des séries et des prévisions)
        model = {"MODEL": dict(forecasts["MODEL"]), "HORIZON": forecasts["HORIZON"], "HOLDOUT": forecasts["HOLDOUT"]}
        inputs.append((fingerprint("naive", model), fingerprint("simulation", dict(series["SIMULATION"]))))
        text = repr((model, dict(series["SIMULATION"])))
        assert environ["S3_BUCKET"] not in text and environ["AWS_S3_ENDPOINT"] not in text
    assert inputs[0] == inputs[1]
