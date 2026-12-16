"""Download step of a ``statflows`` source: plan, download, report.

A project describes a source by a **query planner** (:class:`QueryPlanner`):
given an open API client and the parameter block of the source, it returns the
ordered list of ``statflows`` queries, the codelists it fetched and the
registry fragment of a query (:class:`PlannedQueries`). This module does the
rest, whatever the source:

- :func:`plan_download` caps the planned list (``max_queries``) into a
  :class:`DownloadPlan`;
- :func:`download_planned` runs ``statflows.download_updates`` on it,
  streaming the metrics of every query to the tracker;
- :func:`download_result` turns the ``statflows`` report into a step result:
  run metrics, tags, per-query table, and the failure policy
  (:func:`check_download_report`);
- :func:`run_download` chains the phases with one client, and calls two
  optional callbacks of the project: the publication of the codelists, before
  the download, and an audit of the downloaded data, after it.

``statflows.core.download.download_updates`` isolates errors per query: a failed
query is recorded in ``DownloadReport.errors`` and the run goes on, the query
being retried at the next run. The caller therefore receives a report even when
every query failed. Turning that report into a process exit status is a policy
decision that belongs to the caller, hence this module rather than ``statflows``.

The module needs the ``downloads`` extra, which provides ``statflows``.

``download_updates`` sorts the never-downloaded queries first with a stable
sort: the order of the planned list is therefore the catch-up order.

The parameter block of a source follows the layout read by the pipelines:
``DATAFLOW``; ``parameters.<DATAFLOW>.max_queries``; ``DOWNLOADS.<DATAFLOW>``
(``PATHS.STRUCTURES_PATH``, ``PATHS.LAST_DOWNLOAD_PATH``,
``N_LAST_OBSERVATIONS``, ``MAX_RUNTIME``, ``BUCKET``, ``BUFFERING``,
``MAX_ERROR_RATIO``); ``TRACKING.LOG_ARTIFACTS``. No environment variable and no
YAML path are read here: the API client comes from a factory given by the
caller.
"""
# Importation des modules
from __future__ import annotations
# Modules de base
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta
import itertools
import logging
import threading
from typing import Any, Callable, Dict, List, Mapping, Optional, Protocol, Sequence, Tuple, TypeVar

# Modules de manipulation de données
import pandas as pd

# Modules du package
from armature.ducklake import download_buffering_options
from armature.extras import requires_extra
from armature.steps.result import StepProgress, StepResult, capturing, mark
from armature.tracking import RunTracker, log_metrics_series, rekey_metrics

# Modules d'acquisition des données (statflows)
with requires_extra("downloads"):
    from statflows.core.download import download_updates
    from statflows.core.reports import QueryReport

# Initialisation du logger
logger = logging.getLogger(__name__)

T = TypeVar("T")

# Nombre maximal de types d'erreur détaillés dans le message
_MAX_ERROR_TYPES = 3


# Exception levée lorsque la part de requêtes en échec dépasse le seuil toléré
class DownloadFailureError(RuntimeError):
    """Raised when too many queries of a download run failed."""


# Fonction de validation du seuil d'échec
def _validate_ratio(max_error_ratio: float) -> float:
    """Check that the tolerated failure ratio lies in ``[0, 1]``.

    Args:
        max_error_ratio: Candidate threshold.

    Returns:
        The threshold as a float.

    Raises:
        ValueError: If the threshold is outside ``[0, 1]``.
    """
    ratio = float(max_error_ratio)
    if not 0.0 <= ratio <= 1.0:
        raise ValueError(f"max_error_ratio must lie in [0, 1], got {max_error_ratio!r}")
    return ratio


# Fonction de contrôle du rapport d'un run de téléchargement
def check_download_report(report: Any, max_error_ratio: Optional[float]) -> None:
    """Raise if the share of failed queries of a run exceeds the tolerated ratio.

    The ratio is ``report.errors / len(report.queries)``: ``report.queries``
    holds one entry per *attempted* query, whether it succeeded or not, and
    excludes the queries left unprocessed on an early stop (``stopped_early``).
    A run that attempted nothing never fails. Failed queries are not marked as
    downloaded by ``statflows``, so a tolerated partial failure is retried by the
    next run.

    Args:
        report: ``statflows.core.reports.DownloadReport`` of the run.
        max_error_ratio: Highest tolerated share of failed queries, in
            ``[0, 1]``: ``0`` fails on any error, ``1`` never fails, and any
            value below ``1`` fails a run where every query failed. ``None``
            disables the check.

    Raises:
        DownloadFailureError: If the share of failed queries is strictly
            greater than ``max_error_ratio``.
        ValueError: If ``max_error_ratio`` is outside ``[0, 1]``.

    Examples:
        >>> from types import SimpleNamespace
        >>> ok = SimpleNamespace(errors=1, queries=[object()] * 10)
        >>> check_download_report(ok, 0.5)
        >>> ko = SimpleNamespace(errors=10, queries=[SimpleNamespace(error_type="X", error_message="m")] * 10)
        >>> check_download_report(ko, 0.5)
        Traceback (most recent call last):
            ...
        armature.steps.downloads.DownloadFailureError: 10/10 queries failed (100%), above the tolerated 50%; errors: X x10 (e.g. m)
    """
    # Contrôle désactivé
    if max_error_ratio is None:
        return
    ratio_limit = _validate_ratio(max_error_ratio)

    # Requêtes effectivement tentées (les requêtes non traitées sont exclues)
    attempted = len(report.queries)
    if attempted == 0:
        return
    error_ratio = report.errors / attempted
    if error_ratio <= ratio_limit:
        return

    # Résumé des causes : types d'erreur les plus fréquents et premier message
    failed = [q for q in report.queries if getattr(q, "error_type", None)]
    causes = Counter(q.error_type for q in failed)
    first_message = failed[0].error_message if failed else ""
    detail = ", ".join(
        f"{error_type} x{count}" for error_type, count in causes.most_common(_MAX_ERROR_TYPES)
    )
    raise DownloadFailureError(
        f"{report.errors}/{attempted} queries failed ({error_ratio:.0%}), "
        f"above the tolerated {ratio_limit:.0%}; errors: {detail}"
        + (f" (e.g. {first_message})" if first_message else "")
    )


# Métriques dérivées d'un rapport de téléchargement
def download_run_metrics(report: Any) -> Dict[str, float]:
    """Return the run-level metrics of a download report, ``/``-separated.

    ``statflows`` reports emit dotted keys (``download.errors``); this rekeys them
    with ``/`` separators, since MLflow groups the charts of a run by
    slash-separated prefix, and adds the two shares the run checks rely on, which
    the report does not carry:

    * ``download/error_share``: failed queries over attempted queries
      (``report.queries``), like :func:`check_download_report`;
    * ``download/wait_share``: time spent waiting for the rate limiter over the
      duration of the run.

    Args:
        report: ``statflows.core.reports.DownloadReport`` of the run.

    Returns:
        Metric name -> finite value. A share whose denominator is zero is omitted.

    Examples:
        >>> from types import SimpleNamespace
        >>> report = SimpleNamespace(
        ...     errors=1, queries=[object()] * 4,
        ...     to_metrics=lambda: {"download.errors": 1.0, "download.duration_seconds": 10.0,
        ...                         "download.rate_limit_wait_seconds": 4.0})
        >>> metrics = download_run_metrics(report)
        >>> metrics["download/error_share"], metrics["download/wait_share"]
        (0.25, 0.4)
    """
    metrics = rekey_metrics(report.to_metrics())
    attempted = len(report.queries)
    if attempted:
        metrics["download/error_share"] = report.errors / attempted
    duration = metrics.get("download/duration_seconds", 0.0)
    if duration > 0 and "download/rate_limit_wait_seconds" in metrics:
        metrics["download/wait_share"] = metrics["download/rate_limit_wait_seconds"] / duration
    return metrics


# ──────────────────────────────────────────────────────────────────────
# Planification : protocole du projet, plafond, plan d'un téléchargement
# ──────────────────────────────────────────────────────────────────────

# Requêtes planifiées d'une source, telles que rendues par un planificateur
@dataclass(frozen=True)
class PlannedQueries:
    """Ordered queries of a source, as returned by a :class:`QueryPlanner`.

    Attributes:
        queries: ``statflows`` queries, in download order (the catch-up order:
            ``download_updates`` only moves the never-downloaded ones first,
            with a stable sort), uncapped.
        shard_key: Name of the registry fragment of a query; a module-level
            function, so that the plan can be pickled.
        reference_codes: Codelists fetched for the planning, by dimension,
            handed to the codelist publication of the project (empty when it
            publishes none).

    Examples:
        >>> planned = PlannedQueries(["q1", "q2"], shard_key=str)
        >>> planned.queries, planned.reference_codes
        (['q1', 'q2'], {})
    """

    queries: List[Any]
    shard_key: Callable[[Any], str]
    reference_codes: Dict[str, pd.DataFrame] = field(default_factory=dict)


# Protocole de planification des requêtes d'une source
class QueryPlanner(Protocol):
    """Plan the ordered ``statflows`` queries of one source.

    A planner performs no I/O of its own: the only calls it makes go through
    the API client it receives (codelists, dataflow structures, valid periods),
    so that the same client, and its caches, serves the download afterwards.
    """

    def __call__(
        self, client: Any, params: Mapping[str, Any], runtime: Mapping[str, Any]
    ) -> PlannedQueries:
        """Plan the queries of a source.

        Args:
            client: Open API client of the source.
            params: Parameter block of the source.
            runtime: Runtime parameters of the project.

        Returns:
            The planned queries, uncapped.
        """
        ...


# Fonction de plafonnement du nombre de requêtes
def cap_queries(queries: Sequence[T], max_queries: Optional[int]) -> List[T]:
    """Keep at most ``max_queries`` queries, in list order (optional cap of a run).

    Args:
        queries: Ordered queries.
        max_queries: Maximum number of queries; ``None`` means no cap.

    Returns:
        The (possibly truncated) list of queries.

    Examples:
        >>> cap_queries([1, 2, 3], None)
        [1, 2, 3]
        >>> cap_queries([1, 2, 3], 2)
        [1, 2]
    """
    return list(itertools.islice(queries, max_queries))


# Fonction de lecture du budget de temps d'un téléchargement
def max_runtime(downloads: Mapping[str, Any]) -> timedelta:
    """Return the time budget of a download (``MAX_RUNTIME`` block).

    Args:
        downloads: ``DOWNLOADS.<DATAFLOW>`` block.

    Returns:
        The budget.

    Examples:
        >>> max_runtime({"MAX_RUNTIME": {"WEEKS": 0, "DAYS": 0, "HOURS": 10,
        ...                              "MINUTES": 0, "SECONDS": 0}})
        datetime.timedelta(seconds=36000)
    """
    budget = downloads["MAX_RUNTIME"]
    return timedelta(
        weeks=budget["WEEKS"],
        days=budget["DAYS"],
        hours=budget["HOURS"],
        minutes=budget["MINUTES"],
        seconds=budget["SECONDS"],
    )


# Plan d'un téléchargement : requêtes, codelists des référentiels, clé de fragment
@dataclass
class DownloadPlan:
    """Planned queries of one source and what the following phases need.

    Built by :func:`plan_download` with the API client, then completed by
    :func:`download_planned` with the ``statflows`` report: the phases that
    follow the download (codelist publication, audit of the downloaded data)
    need no client, so they can run in other nodes of the same pod.

    Attributes:
        source: Label of the source (logs, callbacks of the project).
        dataflow: Dataflow identifier.
        planned: Planned queries, uncapped (an audit of the downloaded data
            judges against the full list).
        queries: Queries actually downloaded (capped by ``max_queries``).
        reference_codes: Codelists fetched by the planner, by dimension.
        shard_key: Registry fragment of a query (picklable module function).
        report: ``statflows`` download report, once downloaded.
        result: Result of the download (:func:`download_result`), set by the
            caller that splits the phases, so that a later phase can raise its
            failure.
    """

    source: str
    dataflow: str
    planned: List[Any]
    queries: List[Any]
    reference_codes: Dict[str, pd.DataFrame]
    shard_key: Callable[[Any], str]
    report: Any = None
    result: Optional[StepResult] = None


# Phase 1 : planification des requêtes (seule phase, avec le téléchargement, qui
# interroge l'API)
def plan_download(
    planner: QueryPlanner,
    client: Any,
    *,
    source: str,
    params: Mapping[str, Any],
    runtime: Mapping[str, Any],
) -> DownloadPlan:
    """Plan the queries of a source with the planner of the project.

    Args:
        planner: Planner of the source (see :class:`QueryPlanner`).
        client: Open API client, handed to the planner.
        source: Label of the source.
        params: Parameter block of the source (``DATAFLOW``,
            ``parameters.<DATAFLOW>.max_queries``).
        runtime: Runtime parameters, handed to the planner.

    Returns:
        The plan (``report`` still ``None``).

    Raises:
        KeyError: If a parameter is missing.

    Examples:
        >>> plan = plan_download(
        ...     lambda client, params, runtime: PlannedQueries(["a", "b", "c"], shard_key=str),
        ...     None, source="toy", runtime={},
        ...     params={"DATAFLOW": "D", "parameters": {"D": {"max_queries": 2}}},
        ... )
        >>> plan.planned, plan.queries
        (['a', 'b', 'c'], ['a', 'b'])
    """
    dataflow = params["DATAFLOW"]
    parameters = params["parameters"][dataflow]
    planned = planner(client, params, runtime)
    # Plafond optionnel (null = aucun)
    queries = cap_queries(planned.queries, parameters.get("max_queries"))
    return DownloadPlan(
        source, dataflow, list(planned.queries), queries, planned.reference_codes, planned.shard_key
    )


# ──────────────────────────────────────────────────────────────────────
# Téléchargement et résultat
# ──────────────────────────────────────────────────────────────────────

# Sections des métriques d'une requête : statistiques HTTP et du limiteur de débit à
# part (leurs propres sections dans l'interface MLflow), le reste sous « download/ »
QUERY_SECTIONS: Dict[str, str] = {
    "http": "http",
    "rate_limit": "rate_limit",
    "fetch": "download/fetch",
}
QUERY_SECTION = "download/query"


# Requêtes regroupées par envoi de métriques (le client MLflow découpe en lots de 1 000 métriques)
STREAM_BATCH_SIZE = 50


# Fonction des métriques d'une requête de téléchargement
def query_metrics(query_report: Any) -> Dict[str, float]:
    """Return the metrics of one downloaded query, ``/``-separated, by section.

    Logged once per query, with the query rank as step, so that every metric
    draws a curve over the run. Correspondence with the query report fields:
    ``http.*`` → ``http/…``, ``rate_limit.*`` → ``rate_limit/…``, ``fetch.*`` →
    ``download/fetch/…``, any other numeric field → ``download/query/…``.

    Args:
        query_report: ``statflows`` ``QueryReport`` of the query.

    Returns:
        Metric name -> finite value.

    Examples:
        >>> from statflows.core.reports import QueryReport
        >>> metrics = query_metrics(QueryReport(rows_written=5))
        >>> metrics["download/query/rows_written"], metrics["http/n_requests"]
        (5.0, 0.0)
    """
    metrics: Dict[str, float] = {}
    for name, value in query_report.to_metrics(prefix="").items():
        head, _, rest = name.partition(".")
        if rest and head in QUERY_SECTIONS:
            key = f"{QUERY_SECTIONS[head]}/{rest}"
        else:
            key = f"{QUERY_SECTION}/{name}"
        metrics[key.replace(".", "/")] = value
    return metrics


# Phase 2 : téléchargement incrémental des requêtes planifiées
def download_planned(
    client: Any,
    plan: DownloadPlan,
    table: Any,
    *,
    params: Mapping[str, Any],
    tracker: Optional[RunTracker] = None,
    progress: Optional[StepProgress] = None,
) -> Any:
    """Download the planned queries incrementally, streaming per-query metrics.

    Args:
        client: Open API client (the one of the planning: its codelists and
            structures are cached).
        plan: Plan of the source; its ``report`` is set here.
        table: Handle of the downloaded fact table; its connector is handed to
            ``statflows``.
        params: Parameter block of the source (``DOWNLOADS``).
        tracker: Tracker of the open run (never entered here).
        progress: Holder of the stage reached, named by a failure report.

    Returns:
        The ``statflows`` download report (also stored in ``plan.report``).
    """
    tracker = capturing(tracker)
    downloads = params["DOWNLOADS"][plan.dataflow]

    # Suivi requête par requête : statflows ignore tout du suivi, le rappel est
    # le seul point de contact : les points sont groupés par
    # paquets, un seul appel par paquet, et le rang de la requête reste l'abscisse
    pending: List[Tuple[int, Dict[str, float]]] = []
    queries_seen = itertools.count()
    # Verrou : le téléchargeur peut appeler le rappel depuis plusieurs threads
    buffer_lock = threading.Lock()

    def flush_query_metrics() -> None:
        """Send the buffered per-query metrics in one call."""
        with buffer_lock:
            if pending:
                log_metrics_series(tracker, list(pending))
                pending.clear()

    def stream_query_metrics(query_report: QueryReport) -> None:
        """Buffer one query's diagnostics, sending the buffer when it is full."""
        with buffer_lock:
            pending.append((next(queries_seen), query_metrics(query_report)))
            full = len(pending) >= STREAM_BATCH_SIZE
        if full:
            flush_query_metrics()

    # Téléchargement incrémental (fetch_updates des clients)
    mark(progress, "téléchargement")
    try:
        plan.report = download_updates(
            client=client,
            queries=plan.queries,
            connector=table.connector(),
            structures_path=downloads["PATHS"]["STRUCTURES_PATH"],
            last_download_path=downloads["PATHS"]["LAST_DOWNLOAD_PATH"],
            n_observations=downloads["N_LAST_OBSERVATIONS"],
            fresh_registry=False,
            max_runtime=max_runtime(downloads),
            categorical_threshold=None,
            bucket=downloads["BUCKET"],
            storage_options=None,
            on_query_complete=stream_query_metrics,
            # Partition du registre et des écritures
            **download_buffering_options(downloads.get("BUFFERING"), shard_key=plan.shard_key),
        )
    finally:
        # Paquet incomplet envoyé même en cas d'interruption du téléchargement
        flush_query_metrics()
    return plan.report


# Phase 3 : métriques, tags, table par requête et seuil d'échec du run
def download_result(
    plan: DownloadPlan,
    *,
    params: Mapping[str, Any],
    tracker: Optional[RunTracker] = None,
    progress: Optional[StepProgress] = None,
    reference: Optional[StepResult] = None,
    coverage: Optional[StepResult] = None,
) -> StepResult:
    """Build the result of a download from its report, logging the run metrics.

    The failed queries only fail the step when their share exceeds
    ``MAX_ERROR_RATIO``.

    Args:
        plan: Downloaded plan (``report`` set).
        params: Parameter block of the source (``DOWNLOADS``, ``TRACKING``).
        tracker: Tracker of the open run (never entered here).
        progress: Holder of the stage reached, named by a failure report.
        reference: Result of the codelist publication, kept in ``outputs``.
        coverage: Result of the audit of the downloaded data, kept in
            ``outputs`` and ``children``.

    Returns:
        The step result (see :func:`run_download`).
    """
    tracker = capturing(tracker)
    report = plan.report
    downloads = params["DOWNLOADS"][plan.dataflow]
    log_artifacts = bool((params.get("TRACKING") or {}).get("LOG_ARTIFACTS", True))

    # Métriques, tags et table par requête du run
    mark(progress, "rapport de run")
    metrics = download_run_metrics(report)
    tracker.log_metrics(metrics)
    tags = {
        "dataflow": plan.dataflow,
        "stopped_early": str(report.stopped_early),
        "n_queries_planned": str(report.n_queries_planned),
    }
    tracker.set_tags(tags)
    frame = report.to_frame()
    if log_artifacts and report.queries:
        tracker.log_table(frame, "download/queries.csv")

    # Échec de l'étape : seulement au-delà de la part tolérée de requêtes en erreur
    failures: Dict[str, str] = {}
    failure: Optional[DownloadFailureError] = None
    try:
        check_download_report(report, downloads.get("MAX_ERROR_RATIO"))
    except DownloadFailureError as exc:
        failures, failure = {"téléchargement": str(exc)}, exc
    errors = frame[frame["error_type"].notna()] if "error_type" in frame else frame.iloc[0:0]

    # Logging
    logger.info("Téléchargement terminé : %s", report.to_metrics())
    return StepResult(
        step="download",
        n_units_planned=int(report.n_queries_planned),
        n_units_succeeded=len(report.queries) - int(report.errors),
        failures=failures,
        # Métriques du rapport : celles du run, hors métriques par requête et audit
        metrics=metrics,
        artifacts={"download/queries.csv": frame},
        tags=tags,
        n_units_failed=int(report.errors),
        units_label=f"{int(report.n_queries_planned)} requêtes",
        report_tables={"errors": errors} if len(errors) else {},
        outputs={"report": report, "reference": reference, "coverage": coverage},
        children={"coverage": coverage} if coverage is not None else {},
        failure_exception=failure,
    )


# Fonction d'étape : téléchargement d'une source
def run_download(
    planner: QueryPlanner,
    client_factory: Callable[[], Any],
    table: Any,
    *,
    source: str,
    params: Mapping[str, Any],
    runtime: Mapping[str, Any],
    tracker: Optional[RunTracker] = None,
    progress: Optional[StepProgress] = None,
    publish_codelists: Optional[Callable[[DownloadPlan], Optional[StepResult]]] = None,
    audit: Optional[Callable[[DownloadPlan, RunTracker], Optional[StepResult]]] = None,
) -> StepResult:
    """Plan, download and report one source, logging the run to the tracker.

    Steps, with one API client: planned queries (capped by ``max_queries``),
    publication of the planning codelists by the project (before the download,
    so that it does not depend on it), incremental download with per-query
    metrics streamed to the tracker; then, the client closed, the audit of the
    downloaded data by the project, and the run metrics, tags and per-query
    table. The failed queries only fail the step when their share exceeds
    ``MAX_ERROR_RATIO``. The phases are also exposed one by one
    (:func:`plan_download`, :func:`download_planned`, :func:`download_result`)
    for pipelines that run them as separate nodes of a single pod.

    The callbacks are expected never to raise (a failure of theirs is reported
    in the result they return): an exception would interrupt the step.

    Args:
        planner: Planner of the source (see :class:`QueryPlanner`).
        client_factory: Builds the API client (its credentials included);
            closed by the step.
        table: Handle of the downloaded fact table (for instance a lazy
            :class:`~armature.ducklake.DuckLakeTable`); its connector is
            handed to ``statflows``.
        source: Label of the source.
        params: Parameter block of the source (see the module docstring).
        runtime: Runtime parameters, handed to the planner.
        tracker: Tracker of the open run (never entered here).
        progress: Holder of the stage reached, named by a failure report.
        publish_codelists: Publishes the codelists of the plan
            (``plan.reference_codes``); its result is kept under
            ``outputs["reference"]``. Nothing is published when ``None``.
        audit: Audits the downloaded data from the plan (its ``report`` set)
            and the tracker of the run; its result is kept under
            ``outputs["coverage"]`` and ``children["coverage"]``. No audit when
            ``None``.

    Returns:
        The step result: one unit per planned query, run metrics ``download/*``,
        the per-query table (``download/queries.csv``) for the report sections,
        the failed queries under ``report_tables["errors"]``; ``outputs``
        ``report`` (``statflows`` report), ``reference`` and ``coverage``
        (results of the callbacks). ``failures`` holds the over-threshold
        error, raised as :class:`DownloadFailureError`.

    Raises:
        KeyError: If a parameter is missing.

    Examples:
        >>> result = run_download(
        ...     planner, client_factory, table, source="items", params=params,
        ...     runtime=runtime,
        ... )  # doctest: +SKIP
        >>> result.raise_if_failed()  # doctest: +SKIP
    """
    tracker = capturing(tracker)

    # Planification des requêtes
    mark(progress, "planification des requêtes")
    client = client_factory()
    try:
        plan = plan_download(planner, client, source=source, params=params, runtime=runtime)
        # Codelists publiées depuis celles déjà récupérées par la planification ;
        # avant le téléchargement, dont elles ne dépendent pas
        reference = publish_codelists(plan) if publish_codelists is not None else None
        download_planned(client, plan, table, params=params, tracker=tracker, progress=progress)
    finally:
        client.close()

    # Audit des données téléchargées, client fermé (il n'interroge plus l'API)
    coverage = audit(plan, tracker) if audit is not None else None
    return download_result(
        plan, params=params, tracker=tracker, progress=progress, reference=reference, coverage=coverage
    )
