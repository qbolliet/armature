"""Commande ``run`` d'un projet, appelée par les pods (``python -m <paquet>``).

``kedro run`` reste la commande d'argo-kedro (commande globale de plugin, prioritaire sur
les commandes projet) et ignore ``--params`` : les pods appellent donc la commande du
projet, qui transmet les paramètres d'exécution à la session. L'exécution réelle d'un
projet complet est vérifiée par ``tests/armature/test_toy_project.py`` (lent).
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from click.testing import CliRunner

from armature.kedro import cli


class _FakeSession:
    """Session Kedro simulée : enregistre la création et l'exécution."""

    calls: List[Dict[str, Any]] = []

    def __init__(self, **kwargs: Any) -> None:
        self.created = kwargs

    @classmethod
    def create(cls, **kwargs: Any) -> "_FakeSession":
        session = cls(**kwargs)
        cls.calls.append({"create": kwargs})
        return session

    def __enter__(self) -> "_FakeSession":
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def load_context(self) -> Any:
        return SimpleNamespace(argo=SimpleNamespace(runner=SimpleNamespace(use_memory_datasets=True)))

    def run(self, **kwargs: Any) -> None:
        _FakeSession.calls.append({"run": kwargs})


@pytest.fixture()
def fake_session(monkeypatch: pytest.MonkeyPatch, tmp_path):
    import kedro.framework.session as session_module
    import kedro.framework.startup as startup_module

    import armature.kedro.config as config_module

    _FakeSession.calls = []
    monkeypatch.setattr(session_module, "KedroSession", _FakeSession)
    monkeypatch.setattr(startup_module, "bootstrap_project", lambda path: None)
    # Projet fictif : racine temporaire, environnement fixé (aucun réglage de projet lu)
    monkeypatch.setattr(config_module, "project_path", lambda package=None: tmp_path)
    monkeypatch.setenv("KEDRO_ENV", "local")
    return _FakeSession


def test_run_passes_the_runtime_parameters_and_the_fused_runner(fake_session, tmp_path) -> None:
    from argo_kedro.runners import FusedRunner

    result = CliRunner().invoke(
        cli.run,
        [
            "--pipeline=__default__", "--env=test", "--nodes=fit_model",
            "--params=runtime.FORCE_STEPS=prepare;fit,runtime.FORCE_METRICS=,runtime.FORCE_SCOPE.PERIODS=2020;2021,",
        ],
    )
    assert result.exit_code == 0, result.output
    created, ran = fake_session.calls[0]["create"], fake_session.calls[1]["run"]
    assert created["env"] == "test" and created["project_path"] == tmp_path
    # Valeur vide → None (aucun forçage) ; « ; » conservé à l'intérieur des valeurs
    assert created["runtime_params"] == {
        "runtime": {"FORCE_STEPS": "prepare;fit", "FORCE_METRICS": None, "FORCE_SCOPE": {"PERIODS": "2020;2021"}}
    }
    assert ran["pipeline_names"] == ["__default__"] and ran["node_names"] == ["fit_model"]
    assert isinstance(ran["runner"], FusedRunner) and ran["runner"]._use_memory_datasets is True


def test_run_without_params_runs_the_whole_pipeline(fake_session) -> None:
    result = CliRunner().invoke(cli.run, [])
    assert result.exit_code == 0, result.output
    # Environnement de KEDRO_ENV quand --env est omis
    assert fake_session.calls[0]["create"]["env"] == "local"
    assert fake_session.calls[0]["create"]["runtime_params"] is None
    assert fake_session.calls[1]["run"]["node_names"] is None


def test_a_comma_inside_a_value_is_refused(fake_session) -> None:
    # Kedro découpe --params sur les virgules avant de séparer clés et valeurs
    result = CliRunner().invoke(cli.run, ["--params", "runtime.FORCE_STEPS=prepare,fit"])
    assert result.exit_code != 0 and "must contain a key and a value" in result.output


def test_the_forcing_parameters_reach_the_force_spec() -> None:
    from armature.freshness import ForceSpec

    runtime = {"FORCE_STEPS": "prepare;fit", "FORCE_METRICS": None, "FORCE_METHODS": None}
    # Aucun filtre de périmètre : seules les étapes forcées sont vérifiées ici
    force = ForceSpec.from_runtime(runtime, environ={}, scope_filters=())
    assert set(force.steps) == {"prepare", "fit"}
