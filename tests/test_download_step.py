"""Tests of the generic download step (``armature.steps.downloads``).

A toy planner plans queries on items of a fictional source, a fake client
records its use, and ``download_updates`` is replaced by a fake that reports
every query through the completion callback: no network, no catalog.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, List, Mapping

import pandas as pd
import pytest
pytest.importorskip("statflows")

from statflows.core.reports import DownloadReport, QueryReport  # noqa: E402

from armature.steps import downloads  # noqa: E402
from armature.steps.downloads import (  # noqa: E402
    DownloadFailureError,
    PlannedQueries,
    plan_download,
    query_metrics,
    run_download,
)
from armature.steps.result import StepResult  # noqa: E402
from armature.tracking import NullTracker  # noqa: E402

# Tests propres à l'extra `downloads`
pytestmark = pytest.mark.downloads

# Paramètres d'une source fictive (disposition attendue par l'étape)
DATAFLOW = "ITEMS"


def _params(max_queries: Any = None, max_error_ratio: Any = 0.5) -> Dict[str, Any]:
    """Parameter block of the fictional source."""
    return {
        "DATAFLOW": DATAFLOW,
        "parameters": {DATAFLOW: {"max_queries": max_queries}},
        "DOWNLOADS": {
            DATAFLOW: {
                "PATHS": {"STRUCTURES_PATH": "structures.json", "LAST_DOWNLOAD_PATH": "last.json"},
                "N_LAST_OBSERVATIONS": None,
                "MAX_RUNTIME": {"WEEKS": 0, "DAYS": 0, "HOURS": 1, "MINUTES": 0, "SECONDS": 0},
                "BUCKET": None,
                "MAX_ERROR_RATIO": max_error_ratio,
            }
        },
        "TRACKING": {"LOG_ARTIFACTS": True},
    }


# Fonction de clé de fragment (fonction de module : plan sérialisable)
def region_of(query: str) -> str:
    """Registry fragment of a query: its region."""
    return query.split("/")[0]


def toy_planner(events: List[str]):
    """Planner of six queries (region x item), region-major, recording its call."""

    def planner(client: Any, params: Mapping[str, Any], runtime: Mapping[str, Any]) -> PlannedQueries:
        events.append(f"plan:{client.name}:{runtime['FIRST']}")
        queries = [f"{region}/{item}" for region in ("R1", "R2") for item in ("I1", "I2", "I3")]
        return PlannedQueries(queries, shard_key=region_of, reference_codes={"item": pd.DataFrame()})

    return planner


class FakeClient:
    """API client recording when it is closed."""

    def __init__(self, events: List[str]) -> None:
        self.name = "client"
        self.events = events

    def close(self) -> None:
        self.events.append("close")


class SeriesTracker(NullTracker):
    """Tracker keeping the metric series, the run metrics, tags and tables."""

    def __init__(self) -> None:
        self.series: List[list] = []
        self.metrics: Dict[str, float] = {}
        self.tags: Dict[str, str] = {}
        self.tables: List[str] = []

    def log_metrics_series(self, series: Any) -> None:
        self.series.append(list(series))

    def log_metrics(self, metrics: Mapping[str, float], step: Any = None) -> None:
        self.metrics.update(metrics)

    def set_tags(self, tags: Mapping[str, str]) -> None:
        self.tags.update(tags)

    def log_table(self, frame: Any, path: str) -> None:
        self.tables.append(path)


@pytest.fixture
def fake_download(monkeypatch: pytest.MonkeyPatch):
    """Replace ``download_updates``: one report per query, every third one failed."""
    calls: List[Dict[str, Any]] = []

    def download_updates(**kwargs: Any) -> DownloadReport:
        calls.append(kwargs)
        kwargs["client"].events.append("download")
        reports = []
        for rank, query in enumerate(kwargs["queries"]):
            failed = rank % 3 == 2
            report = QueryReport(
                identity_key=query, rows_written=0 if failed else 10,
                error_type="HTTPError" if failed else None,
                error_message="boom" if failed else None,
            )
            kwargs["on_query_complete"](report)
            reports.append(report)
        errors = sum(report.error_type is not None for report in reports)
        return DownloadReport(
            processed=len(reports), errors=errors, n_queries_planned=len(kwargs["queries"]),
            duration_seconds=4.0, queries=reports,
        )

    monkeypatch.setattr(downloads, "download_updates", download_updates)
    return calls


def test_query_metrics_split_http_and_rate_limiter_sections() -> None:
    metrics = query_metrics(QueryReport(rows_written=5))
    assert {name.split("/")[0] for name in metrics} == {"download", "http", "rate_limit"}
    assert not any(name.startswith("query/") for name in metrics)


def test_plan_download_caps_the_planned_list() -> None:
    events: List[str] = []
    plan = plan_download(
        toy_planner(events), FakeClient(events), source="items",
        params=_params(max_queries=4), runtime={"FIRST": 2020},
    )
    assert plan.planned == ["R1/I1", "R1/I2", "R1/I3", "R2/I1", "R2/I2", "R2/I3"]
    assert plan.queries == plan.planned[:4]
    assert (plan.source, plan.dataflow, plan.shard_key) == ("items", DATAFLOW, region_of)
    assert list(plan.reference_codes) == ["item"] and plan.report is None
    assert events == ["plan:client:2020"]


def test_run_download_phases_metrics_and_callbacks(fake_download, monkeypatch) -> None:
    monkeypatch.setattr(downloads, "STREAM_BATCH_SIZE", 4)
    events: List[str] = []
    tracker = SeriesTracker()
    progress = SimpleNamespace(step=None)

    def publish_codelists(plan) -> StepResult:
        events.append(f"codelists:{sorted(plan.reference_codes)}")
        return StepResult("reference", 1, 1)

    def audit(plan, run_tracker) -> StepResult:
        events.append(f"audit:{plan.report.processed}")
        run_tracker.log_metrics({"coverage/share": 1.0})
        return StepResult("coverage", metrics={"coverage/share": 1.0})

    result = run_download(
        toy_planner(events), lambda: FakeClient(events), SimpleNamespace(connector=lambda: "conn"),
        source="items", params=_params(), runtime={"FIRST": 2020}, tracker=tracker,
        progress=progress, publish_codelists=publish_codelists, audit=audit,
    )
    # Ordre des phases : codelists avant le téléchargement, audit après la fermeture
    assert events == ["plan:client:2020", "codelists:['item']", "download", "close", "audit:6"]
    # Arguments transmis à statflows
    (call,) = fake_download
    assert call["queries"] == ["R1/I1", "R1/I2", "R1/I3", "R2/I1", "R2/I2", "R2/I3"]
    assert call["connector"] == "conn" and call["fresh_registry"] is False
    assert call["last_download_path"] == "last.json" and call["bucket"] is None
    # Métriques par requête envoyées par paquets, rang de la requête en abscisse
    assert [[step for step, _ in batch] for batch in tracker.series] == [[0, 1, 2, 3], [4, 5]]
    # Résultat : 6 requêtes, 2 en échec (33 % <= 50 % toléré)
    assert (result.n_units_planned, result.n_units_succeeded, result.n_units_failed) == (6, 4, 2)
    assert result.failures == {} and result.failure_exception is None
    assert result.metrics["download/error_share"] == pytest.approx(2 / 6)
    assert tracker.metrics["coverage/share"] == 1.0 and "download/error_share" in tracker.metrics
    assert result.tags == {"dataflow": DATAFLOW, "stopped_early": "False", "n_queries_planned": "6"}
    assert tracker.tables == ["download/queries.csv"]
    assert len(result.report_tables["errors"]) == 2
    assert result.outputs["reference"].step == "reference"
    assert result.outputs["coverage"] is result.children["coverage"]
    assert progress.step == "rapport de run"


def test_run_download_without_callbacks_and_above_the_error_threshold(fake_download) -> None:
    events: List[str] = []
    result = run_download(
        toy_planner(events), lambda: FakeClient(events), SimpleNamespace(connector=lambda: None),
        source="items", params=_params(max_queries=3, max_error_ratio=0.1),
        runtime={"FIRST": 2020},
    )
    assert events == ["plan:client:2020", "download", "close"]
    assert fake_download[0]["queries"] == ["R1/I1", "R1/I2", "R1/I3"]
    assert result.outputs["reference"] is None and result.outputs["coverage"] is None
    assert result.children == {}
    # 1 requête sur 3 en échec : au-delà des 10 % tolérés
    assert set(result.failures) == {"téléchargement"}
    assert isinstance(result.failure_exception, DownloadFailureError)


def test_client_is_closed_when_the_download_fails(monkeypatch) -> None:
    events: List[str] = []

    def broken(**kwargs: Any) -> None:
        raise RuntimeError("network down")

    monkeypatch.setattr(downloads, "download_updates", broken)
    with pytest.raises(RuntimeError, match="network down"):
        run_download(
            toy_planner(events), lambda: FakeClient(events), SimpleNamespace(connector=lambda: None),
            source="items", params=_params(), runtime={"FIRST": 2020},
        )
    assert events == ["plan:client:2020", "close"]
