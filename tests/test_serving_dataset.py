"""Tests des jeux au contrat de données publiés à côté des tables plates.

Un jeu est un schéma DuckLake de trois tables (``fact_table``, ``metadata``,
``dataset_metadata``) écrites par ``dt-ducklake-manager`` dans la transaction de la
publication, auditées avant le COMMIT. Catalogues fichiers de l'entrepôt fictif du
conftest, aucune connexion réseau. Le lecteur concurrent est un ``cursor()`` de la
session d'écriture (même instance DuckDB, transaction distincte).
"""

from __future__ import annotations

import copy
from typing import Any, Dict

import pytest

from armature.serving import (
    DatasetContractError,
    ServingPublicationError,
    build_dataset_specs,
    dataset_declaration_errors,
)
from armature.serving.dataset import AGGREGATIONS, DatasetColumn, DatasetSpec, column_mismatches
from armature.steps.serving import ServingContext, SourceTable, publish_serving

# Tests propres à l'extra `ducklake`
pytestmark = pytest.mark.ducklake

# Table plate lue par un jeu (`SOURCE`)
TABLES = {"entity_list": {"SQL": "SELECT DISTINCT CAST(entity AS VARCHAR) AS entity FROM $facts"}}
# Deux jeux : l'un rendu d'un gabarit (libellés FR/EN, hiérarchie, décimal), l'autre lu
# dans une table plate de la même publication
DATASETS: Dict[str, Any] = {
    "entity_scores": {
        "SQL": """
            SELECT CAST(entity AS VARCHAR) AS entity,
                   'Entité ' || entity AS entity_label_fr,
                   'Entity ' || entity AS entity_label_en,
                   CAST(item AS VARCHAR) AS item,
                   CAST(avg(score) * $factor AS DOUBLE) AS score,
                   CAST(avg(score) AS DECIMAL(18, 3)) AS score_rounded
            FROM $facts
            WHERE measure = 'value'
            GROUP BY ALL
        """,
        "PRIMARY_KEY": ["entity", "item"],
        "LABEL": "Scores par entité",
        "DESCRIPTION": "Score moyen de chaque entité et de chaque item",
        "SOURCE_LABEL": "Entrepôt fictif",
        "COLUMNS": {
            "entity": {"LABEL": "Entité", "CATEGORICAL": True},
            "entity_label_fr": {"LABEL": "Libellé de l'entité (FR)", "LABEL_FOR": "entity"},
            "entity_label_en": {"LABEL": "Entity label (EN)", "LABEL_FOR": "entity"},
            "item": {"LABEL": "Item", "PARENT": "entity"},
            "score": {
                "LABEL": "Score", "TYPE": "DOUBLE", "UNIT": "pt", "FORMAT": ".2f",
                "FAMILY": "Scores", "AGGREGATION": "avg", "DESCRIPTION": "Moyenne des scores",
            },
            "score_rounded": {"LABEL": "Score arrondi", "TYPE": "DECIMAL(18,3)"},
        },
    },
    "entity_index": {
        "SOURCE": "entity_list",
        "PRIMARY_KEY": ["entity"],
        "LABEL": "Entités",
        "COLUMNS": {"entity": None},
    },
}


def _context(factor: float = 1.0) -> ServingContext:
    """Entrepôt fictif comme source, facteur des scores comme fragment."""
    return ServingContext(
        sources={"facts": SourceTable("warehouse", "facts")},
        fragments={"factor": repr(float(factor))},
    )


def _publish(world, datasets=None, factor: float = 1.0):
    """Publie la table plate et les jeux."""
    return publish_serving(TABLES, _context(factor), world.catalog, datasets=datasets or DATASETS)


def _schema(world, name: str) -> str:
    """Schéma qualifié d'un jeu."""
    return f'{world.location.catalog_alias}."{name}"'


def _updated_at(conn, world, name: str):
    """Date de dernière écriture d'un jeu."""
    return conn.execute(f"SELECT updated_at FROM {_schema(world, name)}.dataset_metadata").fetchall()[0][0]


def _scores(conn, world):
    """Scores du premier jeu, triés."""
    return conn.execute(
        f"SELECT entity, item, score FROM {_schema(world, 'entity_scores')}.fact_table ORDER BY ALL"
    ).fetchall()


# ──────────────────────────────────────────────────────────────────────
# Déclarations (sans connexion)
# ──────────────────────────────────────────────────────────────────────


def test_valid_declarations_have_no_error() -> None:
    assert dataset_declaration_errors(DATASETS, tables=TABLES, reserved_schemas=["published"]) == []
    assert dataset_declaration_errors(None) == [] and dataset_declaration_errors({}) == []


def test_aggregations_are_those_of_the_contract() -> None:
    from dt_ducklake_manager import ALLOWED_DEFAULT_AGGREGATIONS

    assert AGGREGATIONS == ALLOWED_DEFAULT_AGGREGATIONS


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda d: d["entity_scores"].update(SOURCE="entity_list"), "exactly one of SQL or SOURCE"),
        (lambda d: d["entity_index"].update(SOURCE="unknown"), "SOURCE: unknown is not a flat table"),
        (lambda d: d["entity_scores"].update(PRIMARY_KEY=["entity", "missing"]), "PRIMARY_KEY: undeclared column missing"),
        (lambda d: d["entity_scores"].update(PRIMARY_KEY=[]), "PRIMARY_KEY: non-empty list"),
        (lambda d: d["entity_scores"].pop("LABEL"), "LABEL: title of the dataset expected"),
        (lambda d: d["entity_scores"].update(LABELS="x"), "unknown key LABELS"),
        (lambda d: d["entity_scores"]["COLUMNS"]["score"].update(UNITS="pt"), "COLUMNS.score: unknown key UNITS"),
        (lambda d: d["entity_scores"]["COLUMNS"]["score"].update(AGGREGATION="TOTAL"), "AGGREGATION: TOTAL"),
        (lambda d: d["entity_scores"]["COLUMNS"]["score"].update(CATEGORICAL="yes"), "CATEGORICAL: true or false"),
        (lambda d: d["entity_scores"]["COLUMNS"]["entity_label_fr"].update(LABEL_FOR="nothing"), "LABEL_FOR: undeclared column nothing"),
        (lambda d: d["entity_scores"]["COLUMNS"]["entity_label_fr"].update(LABEL_FOR="entity_label_fr"), "cannot point to itself"),
        (lambda d: d["entity_scores"]["COLUMNS"]["entity_label_en"].update(LABEL_FOR="entity_label_fr"), "is itself a label column"),
        (lambda d: d["entity_scores"]["COLUMNS"]["entity"].update(PARENT="item"), "cycle in the PARENT hierarchy"),
        (lambda d: d.update(published=copy.deepcopy(d["entity_index"])), "schema reserved for the flat tables"),
        (lambda d: d.update(entity_list=copy.deepcopy(d["entity_index"])), "name already taken by a flat table"),
        (lambda d: d.update({"bad-name": {}}), "invalid schema name"),
    ],
)
def test_invalid_declarations_are_reported(change, expected: str) -> None:
    datasets = copy.deepcopy(DATASETS)
    change(datasets)
    errors = dataset_declaration_errors(datasets, tables=TABLES, reserved_schemas=["published"])
    assert any(expected in error for error in errors), errors


def test_build_specs_renders_templates_and_sources() -> None:
    specs = build_dataset_specs(DATASETS, {"facts": "src.f", "factor": "2.0"}, lambda table: f"SELECT * FROM {table}")
    scores, index = specs
    assert "FROM src.f" in scores.sql and "* 2.0" in scores.sql
    assert index.sql == "SELECT * FROM entity_list"
    assert scores.value_labels == {"entity_label_fr": "entity", "entity_label_en": "entity"}
    assert scores.hierarchies == {"item": "entity"} and scores.categorical_overrides == {"entity": True}
    assert scores.column_metadata["score"]["default_aggregation"] == "AVG"
    # Libellé par défaut : le nom de la colonne
    assert index.column_metadata == {"entity": {"label": "entity"}}
    with pytest.raises(DatasetContractError, match="PRIMARY_KEY"):
        build_dataset_specs({"d": {"SQL": "SELECT 1", "PRIMARY_KEY": [], "LABEL": "D", "COLUMNS": {"k": None}}}, {}, str)


def test_column_mismatches_compare_names_and_declared_types() -> None:
    spec = DatasetSpec("d", "", ("k",), (DatasetColumn("k"), DatasetColumn("v", sql_type="DOUBLE")), "D")
    assert column_mismatches(spec, [("k", "BIGINT"), ("v", "DOUBLE")]) == []
    assert column_mismatches(spec, [("k", "BIGINT")]) == ["column v declared but not produced"]
    assert column_mismatches(spec, [("k", "BIGINT"), ("v", "FLOAT")]) == ["column v: type FLOAT produced, DOUBLE declared"]


# ──────────────────────────────────────────────────────────────────────
# Publication
# ──────────────────────────────────────────────────────────────────────


def test_datasets_follow_the_contract_and_pass_its_checks(serving_world) -> None:
    from dt_ducklake_manager import DatabaseAuditor, IssueSeverity, ValidationLevel

    world = serving_world
    result = _publish(world)
    assert not result.failures, result.failures
    assert result["tables"] == ["entity_list"] and result["datasets"] == ["entity_scores", "entity_index"]
    assert result["dataset_rows"] == {"entity_scores": 12, "entity_index": 3}
    assert result.n_units_planned == result.n_units_succeeded == 3
    assert result.metrics["serving/datasets/entity_scores/rows"] == 12.0

    # Relecture par une nouvelle session, comme un lecteur : contrôles complets du contrat
    conn = world.factory(world.location, None, None, create_db_if_missing=False).connect()
    try:
        for name in DATASETS:
            report = DatabaseAuditor(connection=conn, schema=name, catalog_alias=world.location.catalog_alias)
            issues = report.validate_database(ValidationLevel.COMPREHENSIVE).issues
            assert not [i for i in issues if i.severity in (IssueSeverity.HIGH, IssueSeverity.CRITICAL)], issues
        metadata = {
            row[0]: row[1:]
            for row in conn.execute(
                "SELECT name, label, sql_type, is_primary_key, is_categorical, parent_name, label_for, unit, "
                f"display_format, family, description, default_aggregation FROM {_schema(world, 'entity_scores')}.metadata"
            ).fetchall()
        }
        assert metadata["score"] == ("Score", "DOUBLE", False, False, None, None, "pt", ".2f", "Scores", "Moyenne des scores", "AVG")
        assert metadata["entity"][:4] == ("Entité", "VARCHAR", True, True)
        assert metadata["item"][4] == "entity" and metadata["item"][2] is True
        assert metadata["entity_label_fr"][5] == "entity" and metadata["entity_label_en"][5] == "entity"
        # Type physique, paramètres compris
        assert metadata["score_rounded"][1] == "DECIMAL(18,3)"
        described = dict(row[:2] for row in conn.execute(f"DESCRIBE {_schema(world, 'entity_scores')}.fact_table").fetchall())
        assert described["score_rounded"] == "DECIMAL(18,3)"
        label, description, source, cluster_by = conn.execute(
            f"SELECT label, description, source, cluster_by FROM {_schema(world, 'entity_scores')}.dataset_metadata"
        ).fetchall()[0]
        assert (label, description, source) == ("Scores par entité", "Score moyen de chaque entité et de chaque item", "Entrepôt fictif")
        assert cluster_by == '["entity", "item"]'
    finally:
        conn.close()


def test_republication_replaces_the_dataset_and_moves_updated_at(serving_world) -> None:
    world = serving_world
    assert not _publish(world, factor=1.0).failures
    with world.catalog.connect() as conn:
        first, before = _updated_at(conn, world, "entity_scores"), _scores(conn, world)
    assert not _publish(world, factor=2.0).failures
    with world.catalog.connect() as conn:
        assert _updated_at(conn, world, "entity_scores") > first
        after = _scores(conn, world)
    assert [round(row[2], 9) for row in after] == [round(2 * row[2], 9) for row in before]


def test_reader_never_sees_a_half_published_dataset(serving_world) -> None:
    world = serving_world
    assert not _publish(world, factor=1.0).failures
    seen: Dict[str, Any] = {}
    specs = build_dataset_specs(
        DATASETS,
        {"facts": 'warehouse."facts"."fact_table"', "factor": "3.0"},
        lambda table: f"SELECT * FROM {world.catalog.qualified_name(table)}",
    )
    with world.catalog.connect() as conn:
        before, updated = _scores(conn, world), _updated_at(conn, world, "entity_scores")

        def reader(writer) -> None:
            # Lecteur concurrent juste avant le COMMIT : ancien état, ancienne date
            cursor = writer.cursor()
            seen["scores"], seen["updated_at"] = _scores(cursor, world), _updated_at(cursor, world, "entity_scores")

        from armature.steps.serving import build_table_specs

        tables = build_table_specs(TABLES, {"facts": 'warehouse."facts"."fact_table"'})
        world.catalog.publish(tables, "full", before_commit=reader, conn=conn, datasets=specs)
    assert seen == {"scores": before, "updated_at": updated}


def test_failure_of_the_second_dataset_rolls_everything_back(serving_world) -> None:
    world = serving_world
    assert not _publish(world, factor=1.0).failures
    with world.catalog.connect() as conn:
        before, updated = _scores(conn, world), _updated_at(conn, world, "entity_scores")
    broken = copy.deepcopy(DATASETS)
    broken["entity_index"]["COLUMNS"]["undeclared_elsewhere"] = None
    result = _publish(world, datasets=broken, factor=5.0)
    assert result.failures == {"entity_index": result.failures["entity_index"]}
    assert "undeclared_elsewhere declared but not produced" in result.failures["entity_index"]
    assert result.n_units_succeeded == 0 and result["datasets"] == []
    with world.catalog.connect() as conn:
        # Premier jeu écrit puis annulé : données et date inchangées
        assert _scores(conn, world) == before
        assert _updated_at(conn, world, "entity_scores") == updated


def test_code_with_two_labels_fails_the_audit(serving_world) -> None:
    world = serving_world
    assert not _publish(world).failures
    inconsistent = copy.deepcopy(DATASETS)
    # Libellé qui dépend de l'item : un même code reçoit plusieurs libellés
    inconsistent["entity_scores"]["SQL"] = inconsistent["entity_scores"]["SQL"].replace(
        "'Entité ' || entity AS entity_label_fr", "'Entité ' || entity || item AS entity_label_fr"
    )
    result = _publish(world, datasets=inconsistent)
    assert "entity_scores" in result.failures and "audit of the dataset failed" in result.failures["entity_scores"]
    with world.catalog.connect() as conn:
        labels = conn.execute(f"SELECT DISTINCT entity_label_fr FROM {_schema(world, 'entity_scores')}.fact_table").fetchall()
    assert len(labels) == 3


def test_repeated_primary_key_is_refused_not_dropped(serving_world) -> None:
    world = serving_world
    repeated = copy.deepcopy(DATASETS)
    repeated["entity_scores"]["PRIMARY_KEY"] = ["entity"]
    result = _publish(world, datasets=repeated)
    assert "value(s) of the primary key ['entity'] repeated" in result.failures["entity_scores"]


def test_declared_type_is_checked(serving_world) -> None:
    world = serving_world
    wrong = copy.deepcopy(DATASETS)
    wrong["entity_scores"]["COLUMNS"]["score"]["TYPE"] = "FLOAT"
    result = _publish(world, datasets=wrong)
    assert "column score: type DOUBLE produced, FLOAT declared" in result.failures["entity_scores"]


def test_dataset_may_not_take_the_serving_schema(serving_world) -> None:
    world = serving_world
    spec = DatasetSpec(world.location.schema, "SELECT 1 AS k", ("k",), (DatasetColumn("k"),), "D")
    with pytest.raises(ValueError, match="distinct from the serving schema"):
        world.catalog.publish([], "full", datasets=[spec])


def test_flat_publication_without_datasets_is_unchanged(serving_world) -> None:
    result = publish_serving(TABLES, _context(), serving_world.catalog)
    assert not result.failures and result["datasets"] == [] and result["dataset_rows"] == {}
    assert result.units_label == "1 tables (mode full)"
    with pytest.raises(ServingPublicationError):
        serving_world.catalog.publish([], "full", datasets=build_dataset_specs(
            {"d": {"SQL": "SELECT * FROM missing_table", "PRIMARY_KEY": ["k"], "LABEL": "D", "COLUMNS": {"k": None}}},
            {}, str,
        ))
