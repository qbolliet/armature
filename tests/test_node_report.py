"""Rapport de run d'un nœud Kedro : contrôles par unité, nœud inactif, pas des unités.

Tests sans MLflow : les trackers sont des ``CapturingTracker``.
"""

from __future__ import annotations

from armature.steps.result import StepResult
from armature.tracking import CapturingTracker
from armature.tracking.publish import build_node_report, node_unit_runs
from armature.tracking.sections import SectionsRegistry

TRACKING = {
    "CHECKS": {
        "compute_scores": [
            {"metric": "scores/cells/n_total", "op": ">", "threshold": 0, "label": "Cellules"}
        ]
    },
    "REPORT": {"HTML": False},
}
# Registre vide : ces tests portent sur les contrôles et la publication, pas sur les sections
NO_SECTIONS = SectionsRegistry()


# ── Rapport d'un nœud ──────────────────────────────────────────────────────


def test_unit_runs_are_checked_one_by_one() -> None:
    children = {
        "E2017": StepResult("scores", 1, 1, metrics={"scores/cells/n_total": 4.0}),
        "E2022": StepResult("scores", 1, 1, metrics={"scores/cells/n_total": 0.0}),
    }
    result = StepResult("scores", 2, 2, children=children, reportable=False)
    report = build_node_report(
        result, node="compute_scores", tracking=TRACKING, sections=NO_SECTIONS
    )
    labels = [(item.check.label, item.status) for item in report.checks]
    assert labels[2:] == [("Cellules — E2017", "passed"), ("Cellules — E2022", "warning")]
    assert report.health == "warning" and report.units.planned == 2


def test_an_idle_node_is_reported_without_configured_checks() -> None:
    result = StepResult("scores", reportable=False)
    report = build_node_report(
        result, node="compute_scores", tracking=TRACKING, sections=NO_SECTIONS
    )
    assert report.health == "ok" and len(report.checks) == 2
    assert report.key_figures == ["rien à recalculer : toutes les unités sont à jour"]


def test_unit_runs_log_into_the_node_run_at_the_injected_step() -> None:
    calls = []

    class _Recorder(CapturingTracker):
        def log_metrics(self, metrics, step=None):
            calls.append((dict(metrics), step))

    # Pas tiré du libellé de l'unité : l'année de l'édition
    runs = node_unit_runs(_Recorder(), unit_step=lambda label: int(label[1:]))
    with runs("E2017", {"edition": "E2017"}) as run:
        run.tracker.log_metrics({"scores/cells/n_total": 4.0})
        run.tracker.log_metrics({"timing/seconds": 1.0}, step=3)
    assert calls == [({"scores/cells/n_total": 4.0}, 2017), ({"timing/seconds": 1.0}, 3)]

    # Pas indéterminé : chaque appel garde le sien
    calls.clear()
    with node_unit_runs(_Recorder(), unit_step=lambda label: None)("total", {}) as run:
        run.tracker.log_metrics({"scores/cells/n_total": 1.0})
        run.tracker.log_metrics({"timing/seconds": 1.0}, step=3)
    assert calls == [({"scores/cells/n_total": 1.0}, None), ({"timing/seconds": 1.0}, 3)]


# ── Suivi groupé ───────────────────────────────────────────────────────────


def test_stream_sends_every_query_in_batches_and_flushes_the_remainder() -> None:
    from armature.tracking import RecordingTracker, log_metrics_series

    # Le suivi groupé conserve chaque point à son pas
    recorder = RecordingTracker()
    series = [(rank, {"download/query/duration_seconds": float(rank)}) for rank in range(120)]
    log_metrics_series(recorder, series)
    assert len(recorder.calls) == 1  # un seul appel pour la série

    replayed = CapturingTracker()
    recorder.replay(replayed)
    assert replayed.metrics["download/query/duration_seconds"] == 119.0
