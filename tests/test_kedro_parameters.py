"""Tests du chargement de la configuration hors session Kedro (``armature.kedro.config``).

Les fonctions d'étape et les commandes d'administration lisent leurs blocs par
``load_parameters()`` : même fusion que Kedro (arguments des réglages du projet),
environnement choisi par ``KEDRO_ENV``, puis par l'environnement par défaut des réglages.
Le projet lu est le projet de configuration des fixtures (``config_project``).
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from armature.kedro.config import conf_source_path, load_config_section, load_parameters, resolve_env

# Clés racines des fichiers de paramètres du projet de configuration
ROOT_KEYS = {"maintenance", "model", "runtime", "serving"}


def test_every_parameter_file_has_a_single_root_key(config_project: str) -> None:
    """Un fichier par bloc, une clé racine par fichier (fusion Kedro sans doublon)."""
    root = conf_source_path(config_project) / "base"
    roots = set()
    for path in root.glob("parameters_*.yml"):
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert list(document) == [path.stem.removeprefix("parameters_")], path
        roots |= set(document)
    assert roots == ROOT_KEYS
    assert set(load_parameters("base", config_project)) == ROOT_KEYS


def test_environment_defaults_to_kedro_env_then_local(
    config_project: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("KEDRO_ENV", raising=False)
    assert resolve_env(package=config_project) == "local"
    monkeypatch.setenv("KEDRO_ENV", "staging")
    assert resolve_env(package=config_project) == "staging"
    assert load_parameters(package=config_project)["serving"]["SCHEMA"] == "staging_published"
    assert resolve_env("base", config_project) == "base"


def test_local_and_cloud_environments_equal_base_today(config_project: str) -> None:
    """Aucune surcharge effective en local (vide) ni en cloud (N_JOBS nul, comme en base)."""
    base = load_parameters("base", config_project)
    assert load_parameters("local", config_project) == base
    assert load_parameters("cloud", config_project) == base


def test_loaded_parameters_are_independent_copies(config_project: str) -> None:
    """Le cache du chargeur n'est jamais modifié par un appelant."""
    first = load_parameters("base", config_project)
    first["runtime"]["WEEKLY_DAY"] = -1
    assert load_parameters("base", config_project)["runtime"]["WEEKLY_DAY"] == 5


def test_staging_merge_is_recursive_and_replaces_lists(config_project: str) -> None:
    """Surcharge partielle d'un bloc : clés non surchargées conservées, listes remplacées."""
    base, staging = load_parameters("base", config_project), load_parameters("staging", config_project)
    # Clé surchargée et voisine conservée
    assert staging["model"]["LOCATION"]["dbname"] == "staging_model"
    assert staging["model"]["LOCATION"]["schema"] == base["model"]["LOCATION"]["schema"] == "scores"
    # Liste remplacée en entier
    assert base["model"]["REGIONS"] == ["north", "south", "east"]
    assert staging["model"]["REGIONS"] == ["north"]


def test_credentials_are_resolved_from_the_environment(
    config_project: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Identifiants lus par oc.env, entrée composée pour les datasets DuckLake."""
    monkeypatch.setenv("PGHOST", "pg.example")
    monkeypatch.delenv("AWS_SESSION_TOKEN", raising=False)
    credentials = load_config_section("credentials", "base", config_project)
    assert credentials["ducklake_postgres"]["host"] == "pg.example"
    assert credentials["ducklake"]["postgres"] == credentials["ducklake_postgres"]
    assert credentials["ducklake"]["s3"]["session_token"] is None


def test_the_configuration_directory_is_the_conf_source_of_the_project(config_project: str) -> None:
    """La source de configuration est lue dans les réglages, sous la racine du projet."""
    source = conf_source_path(config_project)
    assert source.name == "conf" and (source.parent / "pyproject.toml").is_file()
    assert Path(source / "base" / "credentials.yml").is_file()
