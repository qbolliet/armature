"""Node of the serving stage.

The serving catalog is what a frontend reads (a dashboard, another project):
its tables are rebuilt in one transaction from the source catalogs, attached
read-only, by the SQL templates of ``serving.TABLES``, and so are the datasets
at the data contract of ``serving.DATASETS``, if any (self-described schemas
that a generic reader queries without knowing the project). A failed
publication is rolled back whole: readers keep the previous state.
"""
# Importation des modules
# Modules de base
from typing import Any, Dict, Mapping

# Socle
from armature.ducklake import DuckLakeTable
from armature.kedro.datasets import DuckLakeCatalogs
from armature.kedro.nodes import finish_step, node_reporting
from armature.steps.serving import ServingContext, SourceTable, publish_serving

# Modules du package
from forecast_toy.locations import location, serving_sources
from forecast_toy.reporting import SECTIONS

# Nom du nœud (et de la tâche Argo, et du run MLflow)
NODE = "publish_serving"


# Contexte de rendu des gabarits SQL
def serving_context(parameters: Mapping[str, Any]) -> ServingContext:
    """Return the variables of the serving templates.

    Args:
        parameters: The ``series`` and ``forecasts`` parameters.

    Returns:
        ``$observations`` and ``$forecasts``: the source tables.
    """
    series, forecasts = location(parameters["series"]), location(parameters["forecasts"])
    return ServingContext(sources={
        "observations": SourceTable(series.catalog_alias, series.schema, series.table),
        "forecasts": SourceTable(forecasts.catalog_alias, forecasts.schema, forecasts.table),
    })


# Nœud : publication de service
def publish_serving_node(
    observations: DuckLakeTable,
    forecasts_table: DuckLakeTable,
    catalogs: DuckLakeCatalogs,
    series: Mapping[str, Any],
    forecasts: Mapping[str, Any],
    serving: Mapping[str, Any],
    tracking: Mapping[str, Any],
) -> Dict[str, Any]:
    """Publish the serving tables and datasets in one transaction.

    Args:
        observations: Handle of the observations (received for the lineage).
        forecasts_table: Handle of the forecasts (received for the lineage).
        catalogs: Factory of the written handles (``ducklake.catalogs``).
        series: The ``series`` parameters (location of the observations).
        forecasts: The ``forecasts`` parameters (location of the forecasts).
        serving: The ``serving`` parameters (``LOCATION``, ``TABLES``, optional
            ``DATASETS``).
        tracking: ``tracking`` parameters (report of the run).

    Returns:
        ``catalog`` (handle of the serving catalog), ``metrics`` and ``artifacts``.

    Raises:
        RuntimeError: If the publication failed, once the report is published.
    """
    reporting = node_reporting(NODE, tracking, sections=SECTIONS)
    parameters = {"series": series, "forecasts": forecasts}
    catalog = catalogs.serving(location(serving), serving_sources(parameters))
    result = publish_serving(
        serving["TABLES"], serving_context(parameters), catalog,
        datasets=serving.get("DATASETS"), tracker=reporting.step_tracker,
    )
    return finish_step(result, outputs={"catalog": catalog}, reporting=reporting)
