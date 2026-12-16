"""Tests of the generic serving step (``armature.steps.serving``).

The templates are rendered against the sources and fragments declared by the
caller, then published in one transaction on the fictional warehouse of the
conftest (file DuckLake catalogs, no network).
"""

from __future__ import annotations

import pandas as pd
import pytest

from armature.steps.serving import (
    ServingContext,
    SourceTable,
    build_table_specs,
    checked_identifier,
    empty_table_sql,
    publish_serving,
    render_context,
    render_sql,
)
from armature.tracking import CapturingTracker

# Tests propres à l'extra `ducklake`
pytestmark = pytest.mark.ducklake

# Tables servies : une table partitionnée qui lit l'entrepôt avec un fragment et une
# macro du prélude, une table qui lit une source facultative
TABLES = {
    "cells": {
        "SQL": """
            SELECT CAST(substr(CAST(f."TIME_PERIOD" AS VARCHAR), 1, 4) AS INTEGER) AS year,
                   f."entity", f."item", twice(f."score") AS score
            FROM $facts AS f
            WHERE $measure_filter
        """,
        "PARTITIONED": True,
        "SORT_BY": ["year", "entity", "item"],
    },
    "labels": {"SQL": "SELECT code, label FROM $labels"},
}
# Prélude : macro de session lue par les gabarits
PRELUDE = ("CREATE OR REPLACE TEMP MACRO twice(x) AS 2 * x",)


def _context(world, *, optional: bool = True) -> ServingContext:
    """Sources (l'entrepôt, une table d'étiquettes absente), fragment et prélude."""
    return ServingContext(
        sources={
            "facts": SourceTable("warehouse", "facts"),
            "labels": SourceTable("warehouse", "labels"),
        },
        fragments={"measure_filter": "f.\"measure\" = 'value'"},
        optional_sources={"labels": {"code": "VARCHAR", "label": "VARCHAR"}} if optional else {},
        prelude=PRELUDE,
    )


def _read(conn, world, table: str) -> pd.DataFrame:
    """Relit une table servie."""
    return conn.execute(f"SELECT * FROM {world.catalog.qualified_name(table)}").df()


def test_render_context_replaces_missing_optional_sources() -> None:
    context = _context(None)
    variables, missing = render_context(context, {"warehouse.facts.fact_table"})
    assert variables["facts"] == 'warehouse."facts"."fact_table"'
    assert variables["labels"] == empty_table_sql({"code": "VARCHAR", "label": "VARCHAR"})
    assert variables["measure_filter"] == "f.\"measure\" = 'value'"
    assert missing == ["labels"]
    # Source présente : nom qualifié, rien de manquant
    variables, missing = render_context(
        context, {"warehouse.facts.fact_table", "warehouse.labels.fact_table"}
    )
    assert variables["labels"] == 'warehouse."labels"."fact_table"' and missing == []


def test_fragments_override_sources_and_mandatory_sources_stay_named() -> None:
    context = ServingContext(
        sources={"facts": SourceTable("warehouse", "facts")},
        fragments={"facts": "(SELECT 1)"},
    )
    assert render_context(context, set()) == ({"facts": "(SELECT 1)"}, [])
    mandatory = ServingContext(sources={"facts": SourceTable("warehouse", "facts")})
    assert render_context(mandatory, set()) == ({"facts": 'warehouse."facts"."fact_table"'}, [])


def test_table_specs_follow_the_declarations() -> None:
    variables, _ = render_context(_context(None), set())
    specs = build_table_specs(TABLES, variables)
    assert [spec.name for spec in specs] == ["cells", "labels"]
    assert specs[0].partitioned and specs[0].sort_by == ("year", "entity", "item")
    assert "warehouse.\"facts\"" in specs[0].sql and "$" not in specs[0].sql
    assert not specs[1].partitioned and specs[1].sort_by == ()
    with pytest.raises(ValueError):
        build_table_specs({"bad name": {"SQL": "SELECT 1"}}, {})


def test_render_unknown_variable_raises() -> None:
    with pytest.raises(KeyError):
        render_sql("SELECT * FROM $unknown", {})


def test_unsafe_identifiers_are_rejected() -> None:
    assert checked_identifier("item_2", "column") == "item_2"
    with pytest.raises(ValueError):
        checked_identifier('x" OR 1=1', "column")


def test_publish_renders_fragments_prelude_and_stand_ins(serving_world) -> None:
    world = serving_world
    tracker = CapturingTracker()
    result = publish_serving(
        TABLES,
        _context(world),
        world.catalog,
        quality_queries={"cells/rows": "SELECT count(*) FROM $serving.cells"},
        tracker=tracker,
    )
    assert result.failures == {}
    assert result["tables"] == ["cells", "labels"]
    assert result["missing_sources"] == ["labels"]
    # 2 périodes x 3 entités x 4 items x 2 directions, mesure « value » seulement
    assert result["rows"] == {"cells": 48, "labels": 0}
    assert result.metrics["serving/cells/rows"] == 48.0
    assert result.metrics["serving/missing_sources"] == 1.0
    assert result.metrics["serving/n_failures"] == 0.0
    assert result.metrics["serving/mode_full"] == 1.0
    assert result.tags == {"mode": "full", "missing_sources": "labels"}
    assert (result.n_units_planned, result.n_units_succeeded) == (2, 2)
    assert tracker.metrics["serving/n_failures"] == 0.0
    with world.catalog.connect() as conn:
        cells = _read(conn, world, "cells")
        source = conn.execute(
            f"SELECT sum(score) FROM {world.source} WHERE measure = 'value'"
        ).fetchall()[0][0]
    # Macro du prélude appliquée : chaque score doublé
    assert cells["score"].sum() == pytest.approx(2 * source)


def test_a_faulty_context_factory_is_a_publication_failure(serving_world) -> None:
    world = serving_world

    def faulty() -> ServingContext:
        raise ValueError("Invalid method 'x y': expected a plain SQL identifier")

    result = publish_serving(TABLES, faulty, world.catalog)
    assert set(result.failures) == {"publication"}
    assert "plain SQL identifier" in result.failures["publication"]
    assert result["tables"] == [] and result.n_units_succeeded == 0
    assert result.metrics["serving/n_failures"] == 1.0
    with world.catalog.connect() as conn:
        assert world.catalog.existing_tables(conn) >= {"warehouse.facts.fact_table"}
        published = conn.execute(
            "SELECT count(*) FROM duckdb_tables() WHERE schema_name = 'dashboard'"
        ).fetchall()[0][0]
    assert published == 0


def test_a_missing_mandatory_source_rolls_everything_back(serving_world) -> None:
    world = serving_world
    publish_serving(TABLES, _context(world), world.catalog)
    result = publish_serving(TABLES, _context(world, optional=False), world.catalog)
    assert result.failures and result["tables"] == []
    with world.catalog.connect() as conn:
        # L'état précédent reste servi
        assert len(_read(conn, world, "cells")) == 48
