"""Shared fixtures of the project tests.

The ``test`` environment keeps everything under one folder, given by
``FORECAST_TOY_TEST_ROOT``: DuckLake catalogs on files, freshness registries and
the MLflow file store. Each test that runs the project gets its own folder.
"""
# Importation des modules
# Modules de base
import os
import subprocess
import sys
from pathlib import Path
from typing import Dict

import pytest

# Racine du projet : dossier courant des commandes lancées en sous-processus
PROJECT_ROOT = Path(__file__).resolve().parents[1]
# Variable de la racine de l'environnement `test`
TEST_ROOT_ENV = "FORECAST_TOY_TEST_ROOT"
# Délai d'une commande : chaque appel démarre un interpréteur et charge Kedro
TIMEOUT_SECONDS = 900


# Environnement d'une commande du projet
def command_environment(test_root: Path, **extra: str) -> Dict[str, str]:
    """Return the environment of a project command run under ``test_root``.

    Args:
        test_root: Root folder of the ``test`` environment.
        **extra: Additional variables.

    Returns:
        The variables: no inherited MLflow or Kedro environment, MLflow file
        store under ``test_root`` (explicitly allowed, as MLflow 3 requires).
    """
    variables = {key: value for key, value in os.environ.items() if not key.startswith(("MLFLOW_", "KEDRO_ENV"))}
    variables.update({
        TEST_ROOT_ENV: str(test_root),
        "MLFLOW_TRACKING_URI": (test_root / "mlruns").as_uri(),
        "MLFLOW_ALLOW_FILE_STORE": "true",
        "MLFLOW_DISABLE_AGENT_HINT": "1",
        "KEDRO_DISABLE_TELEMETRY": "true",
        "PYTHONIOENCODING": "utf-8",
        **extra,
    })
    return variables


# Exécution d'une commande du projet
def run_command(test_root: Path, *args: str, **extra: str) -> subprocess.CompletedProcess:
    """Run ``python <args>`` in the project folder, under the ``test`` root.

    Args:
        test_root: Root folder of the ``test`` environment.
        *args: Arguments of the interpreter (``-m``, module, options).
        **extra: Additional environment variables.

    Returns:
        The completed process (output captured as text).
    """
    return subprocess.run(
        [sys.executable, *args], cwd=PROJECT_ROOT, env=command_environment(test_root, **extra),
        capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_SECONDS,
    )


# Vérification du succès d'une commande
def succeeded(result: subprocess.CompletedProcess) -> str:
    """Return the output of a command, failing the test with its output otherwise.

    Args:
        result: Completed process.

    Returns:
        Its standard output.
    """
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


@pytest.fixture
def test_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Root of the ``test`` environment, also set for the in-process tests."""
    monkeypatch.setenv(TEST_ROOT_ENV, str(tmp_path))
    monkeypatch.setenv("MLFLOW_ALLOW_FILE_STORE", "true")
    return tmp_path
