"""Contrôle d'un fragment de dépôt plateforme et bloc d'exposition de ``project.yaml``.

Un fragment (``project.yaml`` et ses fichiers de valeurs) se copie sans retouche dans un
dépôt plateforme : schéma versionné du contrat, variables d'instance de la liste fermée et
seulement là où la plateforme les remplace, références croisées que la plateforme ne
vérifie qu'au rendu. Fragments écrits dans un dossier temporaire, aucun réseau.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Callable, Dict

import pytest
import yaml
from click.testing import CliRunner

from armature.cli import cli
from armature.deploy.platform import (
    API_BLOCK_BEGIN,
    API_BLOCK_END,
    ApiCatalog,
    fragment_errors,
    known_variable,
    project_schema,
    render_api_block,
    update_api_block,
)

# Fragment valide : un composant, un environnement avec bases et exposition, deux rôles
PROJECT: Dict[str, Any] = {
    "contractVersion": 1,
    "name": "example-pipeline",
    "components": {
        "pipeline": {
            "chart": {"name": "example-pipeline", "version": "1.0.0"},
            "requires": ["postgresql", "mlflow", "argo-workflows"],
            "instanceValues": {
                "image": {"repository": "${registries.images.default}/example", "tag": "${image.tag}"},
                "env": {"S3_BUCKET": "${s3.bucket}", "AWS_S3_ENDPOINT": "${s3.endpoint}"},
                "argo": {"version": "${services.argo-workflows.version}"},
            },
        },
    },
    "environments": {
        "cloud": {
            "components": {"pipeline": {"release": "example", "valueFiles": ["values/cloud.yaml"]}},
            "databases": [{"name": "example_serving", "owner": "example_writer"}],
            "api": {"catalogs": {"example_serving": {
                "database": "example_serving",
                "dataPath": "s3://${s3.bucket}/example/serving/",
                "schemas": ["scores"],
                "postgres": {"existingSecret": "example-reader-password", "userKey": "username", "passwordKey": "password"},
            }}},
        },
    },
    "roles": [
        {"name": "example_writer", "access": "owner", "passwordSecret": "example-writer-password"},
        {"name": "example_reader", "access": "read", "passwordSecret": "example-reader-password"},
    ],
    "secrets": [{"name": "example-s3-credentials", "keys": ["AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"]}],
}


def _write(folder: Path, project: Dict[str, Any], values: str = "kedroEnv: cloud\n") -> Path:
    """Écrit un fragment : project.yaml et values/cloud.yaml."""
    (folder / "values").mkdir(parents=True, exist_ok=True)
    (folder / "project.yaml").write_text(yaml.safe_dump(project, sort_keys=False), encoding="utf-8")
    (folder / "values" / "cloud.yaml").write_text(values, encoding="utf-8")
    return folder


def _errors(tmp_path: Path, change: Callable[[Dict[str, Any]], Any]) -> list:
    project = copy.deepcopy(PROJECT)
    change(project)
    return fragment_errors(_write(tmp_path, project))


def test_a_valid_fragment_has_no_error(tmp_path: Path) -> None:
    assert fragment_errors(_write(tmp_path, PROJECT)) == []


def test_the_schema_of_each_contract_version_is_shipped() -> None:
    schema = project_schema(1)
    catalog = schema["definitions"]["environment"]["properties"]["api"]["properties"]["catalogs"]
    assert set(catalog["additionalProperties"]["properties"]) == {"database", "dataPath", "schemas", "postgres"}
    with pytest.raises(KeyError, match="contractVersion 2 unknown"):
        project_schema(2)


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda p: p.update(contractVersion=2), "contractVersion 2 unknown"),
        (lambda p: p.update(owner="me"), "Additional properties are not allowed ('owner' was unexpected)"),
        (lambda p: p["components"]["pipeline"]["chart"].update(version="1.0"), "chart.version"),
        (lambda p: p["components"]["pipeline"]["instanceValues"]["env"].update(KEY="${s3.access_key}"),
         "unknown variable ${s3.access_key}"),
        (lambda p: p.update(description="bucket ${s3.bucket}"), "description: ${s3.bucket} would stay literal"),
        (lambda p: p["environments"]["cloud"]["components"]["pipeline"].update(valueFiles=["values/missing.yaml"]),
         "values/missing.yaml not found"),
        (lambda p: p["environments"]["cloud"]["databases"].append({"name": "other", "owner": "nobody"}),
         "owned by an undeclared role, nobody"),
        (lambda p: p["environments"]["cloud"]["databases"].append({"name": "other", "owner": "example_reader"}),
         "whose access is not owner"),
        (lambda p: p["environments"]["cloud"]["api"]["catalogs"]["example_serving"].update(database="unknown"),
         "database unknown not declared in this environment"),
        (lambda p: p["environments"]["cloud"]["api"]["catalogs"]["example_serving"]["postgres"].update(
            existingSecret="example-writer-password"), "neither the passwordSecret of a read role nor a declared secret"),
        (lambda p: p["environments"].update(staging=copy.deepcopy(p["environments"]["cloud"])), "release example used twice"),
        (lambda p: p["secrets"][0].update(components=["frontend"]), "read by an unknown component, frontend"),
    ],
)
def test_errors_are_reported(tmp_path: Path, change, expected: str) -> None:
    errors = _errors(tmp_path, change)
    assert any(expected in error for error in errors), errors


def test_value_files_are_cited_and_hold_no_variable(tmp_path: Path) -> None:
    folder = _write(tmp_path, PROJECT, values="image:\n  tag: ${image.tag}\n")
    (folder / "values" / "unused.yaml").write_text("kedroEnv: cloud\n", encoding="utf-8")
    errors = fragment_errors(folder)
    assert "values/unused.yaml: value file cited by no environment" in errors
    assert any(error.startswith("values/cloud.yaml: image.tag: ${image.tag} would stay literal") for error in errors)


def test_known_variables_are_the_closed_list_of_the_platform() -> None:
    known = ["project", "environment", "namespace", "domain", "host", "ingress.className", "image.tag",
             "registries.images.default", "registries.charts.other-registry", "s3.bucket", "s3.endpoint",
             "s3.region", "services.postgresql.secretName", "services.mlflow.address", "services.api.version"]
    unknown = ["s3", "s3.secret", "registries.images", "services.mlflow.password", "services.cache.address", "image"]
    assert all(known_variable(name) for name in known)
    assert not any(known_variable(name) for name in unknown)


def test_the_command_checks_a_fragment(tmp_path: Path) -> None:
    runner = CliRunner()
    good = runner.invoke(cli, ["platform", "check", str(_write(tmp_path / "good", PROJECT))])
    assert good.exit_code == 0 and "conforms to the platform contract" in good.output
    broken = copy.deepcopy(PROJECT)
    broken["components"]["pipeline"]["instanceValues"]["env"]["X"] = "${s3.secret}"
    bad = runner.invoke(cli, ["platform", "check", str(_write(tmp_path / "bad", broken))])
    assert bad.exit_code == 1 and "unknown variable ${s3.secret}" in bad.output


# ──────────────────────────────────────────────────────────────────────
# Bloc d'exposition
# ──────────────────────────────────────────────────────────────────────

CATALOG = ApiCatalog("example_serving", "example_serving", "example/serving", ("scores",), "example-reader-password")


def _fragment_with_markers(tmp_path: Path) -> Path:
    """project.yaml dont le bloc d'exposition est encore vide, entre ses marqueurs."""
    project = copy.deepcopy(PROJECT)
    del project["environments"]["cloud"]["api"]
    text = yaml.safe_dump(project, sort_keys=False).replace(
        "roles:\n", f"    {API_BLOCK_BEGIN}\n    {API_BLOCK_END}\nroles:\n", 1)
    folder = _write(tmp_path, PROJECT)
    (folder / "project.yaml").write_text(text, encoding="utf-8")
    return folder / "project.yaml"


def test_the_exposure_block_is_written_then_up_to_date(tmp_path: Path) -> None:
    path = _fragment_with_markers(tmp_path)
    before = path.read_text(encoding="utf-8")
    assert update_api_block(path, [CATALOG], check=True) is True
    assert path.read_text(encoding="utf-8") == before
    assert update_api_block(path, [CATALOG]) is True
    assert update_api_block(path, [CATALOG], check=True) is False
    written = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert written["environments"]["cloud"]["api"] == PROJECT["environments"]["cloud"]["api"]
    assert fragment_errors(path.parent) == []
    # Changement des paramètres : bloc périmé, puis réécrit à la même place
    other = ApiCatalog("example_serving", "example_serving", "example/serving", ("scores", "ranks"), "example-reader-password")
    assert update_api_block(path, [other], check=True) is True
    update_api_block(path, [other])
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["environments"]["cloud"]["api"]["catalogs"][
        "example_serving"]["schemas"] == ["scores", "ranks"]


def test_the_exposure_block_needs_its_markers(tmp_path: Path) -> None:
    path = _write(tmp_path, PROJECT) / "project.yaml"
    with pytest.raises(ValueError, match="one line '# >>> api-fragment'"):
        update_api_block(path, [CATALOG])
    with pytest.raises(ValueError, match="At least one catalog"):
        render_api_block([])
    with pytest.raises(ValueError, match="declared twice"):
        render_api_block([CATALOG, CATALOG])
