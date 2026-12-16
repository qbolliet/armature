"""Réglages Kedro d'un projet fictif construits par ``armature.kedro.settings.project_settings``.

Les invariants du socle sont vérifiés sur un dossier de configuration temporaire chargé par
le vrai ``OmegaConfigLoader`` : ordre des hooks, plugin kedro-mlflow désactivé, fusion
« douce » des paramètres, résolveurs de l'espace de noms, motifs de configuration.
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict

import pytest

# Réglages d'un projet : le hook de suivi vient de l'extra `mlflow`
pytest.importorskip("kedro_mlflow")

from armature.freshness import ScopeFilter  # noqa: E402
from armature.kedro.hooks import RunHooks  # noqa: E402
from armature.kedro.mlflow_hook import GuardedMlflowHook  # noqa: E402
from armature.kedro.settings import CONFIG_PATTERNS, ProjectSettings, project_settings  # noqa: E402

REGIONS = ScopeFilter("regions", ("region",))


def _settings(**kwargs) -> ProjectSettings:
    return project_settings("toy", test_root_env="TOY_TEST_ROOT", **kwargs)


def _write(root: Path, files: Dict[str, str]) -> Path:
    """Écrit un dossier de configuration temporaire (chemin relatif -> contenu YAML)."""
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    # Environnement d'exécution par défaut : dossier exigé par Kedro, même vide
    (root / "local").mkdir(exist_ok=True)
    return root


def _loader(root: Path, settings: ProjectSettings, env: str = "local"):
    return settings.config_loader_class(conf_source=str(root), env=env, **settings.config_loader_args)


def test_the_tracking_hook_is_registered_after_the_run_hooks() -> None:
    settings = _settings(scope_filters=(REGIONS,))
    run_hooks, mlflow_hook = settings.hooks
    # pluggy appelle d'abord le dernier hook enregistré : le run MLflow est ouvert avant d'être tagué
    assert isinstance(run_hooks, RunHooks) and isinstance(mlflow_hook, GuardedMlflowHook)
    assert run_hooks.scope_filters == (REGIONS,)
    assert settings.disable_hooks_for_plugins == ("kedro_mlflow",)


def test_identity_and_defaults_of_the_loader() -> None:
    settings = _settings(conf_source="config", base_env="common", default_run_env="dev")
    assert (settings.namespace, settings.conf_source) == ("toy", "config")
    args = settings.config_loader_args
    assert (args["base_env"], args["default_run_env"]) == ("common", "dev")
    assert sorted(args["custom_resolvers"]) == ["toy.env", "toy.test_root"]


def test_project_patterns_complete_those_of_the_skeleton() -> None:
    patterns = _settings(extra_config_patterns={"experiments": ("experiments*",)}).config_loader_args["config_patterns"]
    assert patterns == {**{name: list(globs) for name, globs in CONFIG_PATTERNS.items()}, "experiments": ["experiments*"]}
    with pytest.raises(ValueError, match="argo"):
        _settings(extra_config_patterns={"argo": ("workflows*",)})


def test_an_environment_overrides_a_few_keys_and_replaces_lists(tmp_path: Path) -> None:
    root = _write(tmp_path, {
        "base/parameters_model.yml": "model:\n  N_JOBS: 2\n  REGIONS: [north, south]\n  FIT: {alpha: 1, beta: 2}\n",
        "dev/parameters_model.yml": "model:\n  REGIONS: [east]\n  FIT: {beta: 3}\n",
    })
    parameters = _loader(root, _settings(), env="dev")["parameters"]
    assert parameters["model"] == {"N_JOBS": 2, "REGIONS": ["east"], "FIT": {"alpha": 1, "beta": 3}}


def test_the_namespace_resolvers_read_only_their_variables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _write(tmp_path / "conf", {
        "base/parameters_paths.yml": "paths:\n  STATE: '${toy.test_root:state}'\n",
        "base/mlflow.yml": "server:\n  mlflow_tracking_uri: '${toy.env:MLFLOW_TRACKING_URI,null}'\n",
    })
    monkeypatch.setenv("TOY_TEST_ROOT", str(tmp_path / "work"))
    monkeypatch.setenv("MLFLOW_TRACKING_URI", "file:///tmp/mlruns")
    loader = _loader(root, _settings())
    assert loader["parameters"]["paths"]["STATE"] == (tmp_path / "work").resolve().as_posix() + "/state"
    assert loader["mlflow"]["server"]["mlflow_tracking_uri"] == "file:///tmp/mlruns"


def test_a_secret_cannot_reach_the_parameters(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _write(tmp_path, {"base/parameters_db.yml": "db:\n  PASSWORD: '${toy.env:PGPASSWORD,null}'\n"})
    monkeypatch.setenv("PGPASSWORD", "secret")
    with pytest.raises(Exception, match="not readable outside the credentials"):
        _loader(root, _settings())["parameters"]
