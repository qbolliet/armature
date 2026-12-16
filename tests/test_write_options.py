"""Options d'écriture DuckLake : téléchargements et étapes de calcul.

- ``download_buffering_options`` : bloc ``BUFFERING`` d'une configuration de
  téléchargement → arguments de ``download_updates`` ;
- ``compute_write_options`` : options de ``write_dataframe`` des étapes de calcul,
  vérifiées sur un catalogue DuckLake fichier (ajout de colonne, instantané).
"""

from __future__ import annotations

import inspect
from typing import Any

import pandas as pd
import pytest

pytest.importorskip("dt_ducklake_manager")

from dt_ducklake_manager.tables import FACT_TABLE, write_dataframe  # noqa: E402

from armature.ducklake import compute_write_options, download_buffering_options  # noqa: E402

# Tests propres à l'extra `ducklake`
pytestmark = pytest.mark.ducklake


def _shard_key(query: Any) -> str:
    """Clé de fragment factice d'une requête."""
    return "shard"


# ──────────────────────────────────────────────────────────────────────
# Options de téléchargement
# ──────────────────────────────────────────────────────────────────────


def test_buffering_defaults_reproduce_unbuffered_behaviour() -> None:
    options = download_buffering_options(None, environ={})
    assert options["registry_flush_every"] == 1
    assert options["registry_flush_seconds"] is None
    assert options["write_batch_rows"] is None and options["write_batch_queries"] is None
    assert options["registry_shard_key"] is None and options["run_id"] is None


def test_shard_registry_requires_a_shard_key() -> None:
    with pytest.raises(ValueError, match="SHARD_REGISTRY"):
        download_buffering_options({"SHARD_REGISTRY": True}, environ={})


def test_shard_registry_false_drops_the_key() -> None:
    options = download_buffering_options({"SHARD_REGISTRY": False}, shard_key=_shard_key, environ={})
    assert options["registry_shard_key"] is None


def test_buffering_run_id_comes_from_workflow_id() -> None:
    assert download_buffering_options(None, environ={"WORKFLOW_ID": "wf-1"})["run_id"] == "wf-1"


# ──────────────────────────────────────────────────────────────────────
# Options d'écriture des étapes de calcul
# ──────────────────────────────────────────────────────────────────────


def test_compute_write_options_without_workflow_id() -> None:
    options = compute_write_options("compute_x orders", environ={})
    assert options == {
        "update_options": {"allow_new_columns": True, "compact_after_update": False},
        "run_id": None,
        "commit_message": "compute_x orders",
    }
    # Les trois clés existent dans la signature installée de write_dataframe
    assert {"update_options", "run_id", "commit_message"} <= set(inspect.signature(write_dataframe).parameters)


def test_compute_write_options_with_workflow_id() -> None:
    assert compute_write_options("m", environ={"WORKFLOW_ID": "wf-7k2qd"})["run_id"] == "wf-7k2qd"
    assert compute_write_options("m", environ={"WORKFLOW_ID": ""})["run_id"] is None


def test_write_dataframe_adds_new_metric_column(ducklake_conn) -> None:
    """Une nouvelle métrique (colonne) est ajoutée à la table, les lignes non touchées valent NULL."""
    conn, alias = ducklake_conn
    options = compute_write_options("compute_x unit", environ={"WORKFLOW_ID": "wf-1"})

    first = pd.DataFrame({"id": [1, 2], "mean": [0.1, 0.2]})
    assert write_dataframe(conn, first, ["id"], catalog_alias=alias, schema="s1", **options) is True

    second = pd.DataFrame({"id": [2, 3], "mean": [0.5, 0.3], "spread": [7.0, 8.0]})
    assert write_dataframe(conn, second, ["id"], catalog_alias=alias, schema="s1", **options) is False

    rows = conn.execute(f'SELECT id, mean, spread FROM {alias}.s1.{FACT_TABLE} ORDER BY id').fetchall()
    assert rows[0][:2] == (1, 0.1) and pd.isna(rows[0][2])
    assert rows[1] == (2, 0.5, 7.0)
    assert rows[2] == (3, 0.3, 8.0)
