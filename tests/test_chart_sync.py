"""Copie des fichiers du socle dans le chart backend d'un projet (``armature chart sync``).

Le script de pré-vol et le schéma de valeurs sont livrés par le paquet ``armature`` et
recopiés dans le chart du projet, dont les templates de la bibliothèque lisent les
fichiers. Les tests portent sur un chart temporaire.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from armature.cli import cli
from armature.deploy.chart import CHART_COPIES, chart_files, stale_files, sync_chart

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def chart(tmp_path: Path) -> Path:
    """Chart vide (seulement ``Chart.yaml``)."""
    folder = tmp_path / "example-pipeline"
    folder.mkdir()
    (folder / "Chart.yaml").write_text("apiVersion: v2\nname: example-pipeline\nversion: 0.1.0\n", encoding="utf-8")
    return folder


def test_package_ships_every_chart_file() -> None:
    """Chaque fichier déclaré est livré par le paquet, non vide."""
    files = chart_files()
    assert set(files) == set(CHART_COPIES.values())
    assert all(files.values())


def test_sync_writes_then_reports_nothing(chart: Path) -> None:
    """Un chart vide reçoit toutes les copies ; une seconde copie ne réécrit rien."""
    assert stale_files(chart) == sorted(CHART_COPIES.values())
    assert sync_chart(chart) == sorted(CHART_COPIES.values())
    assert (chart / "files" / "armature" / "preflight.py").read_bytes() == chart_files()["files/armature/preflight.py"]
    assert stale_files(chart) == [] and sync_chart(chart) == []


def test_modified_copy_is_stale(chart: Path) -> None:
    """Une copie modifiée à la main est signalée, puis rétablie."""
    sync_chart(chart)
    (chart / "values.schema.json").write_text("{}", encoding="utf-8")
    assert stale_files(chart) == ["values.schema.json"]
    assert sync_chart(chart) == ["values.schema.json"]


def test_a_folder_without_chart_is_refused(tmp_path: Path) -> None:
    """Un dossier sans ``Chart.yaml`` n'est pas un chart."""
    with pytest.raises(FileNotFoundError, match="Chart.yaml"):
        stale_files(tmp_path)


def test_cli_check_then_sync(chart: Path) -> None:
    """``--check`` échoue sur un chart périmé sans rien écrire ; la copie le met à jour."""
    runner = CliRunner()
    checked = runner.invoke(cli, ["chart", "sync", "--check", str(chart)])
    assert checked.exit_code == 1 and "stale copies" in checked.output
    assert not (chart / "values.schema.json").exists()
    synced = runner.invoke(cli, ["chart", "sync", str(chart)])
    assert synced.exit_code == 0 and "Written" in synced.output
    assert runner.invoke(cli, ["chart", "sync", "--check", str(chart)]).exit_code == 0


def test_library_schema_is_the_shipped_one() -> None:
    """Le schéma livré avec la bibliothèque Helm est celui du paquet.

    Il est rangé hors de la racine de la bibliothèque : Helm validerait sinon les valeurs
    propres à la dépendance (vides) contre ses champs requis.
    """
    library = ROOT / "helm" / "armature-pipeline" / "schema" / "values.schema.json"
    assert library.read_bytes() == chart_files()["values.schema.json"]
