"""Tables Parquet des projets générés sans DuckLake, en local et sur S3 simulé.

Le module ``files.py`` du template ne contient aucune expression Jinja : il est chargé
depuis le template même, sans rendre de projet. L'écriture est idempotente sur la clé
naturelle, ne touche que les fichiers des partitions écrites et ne laisse jamais de fichier
à moitié écrit ; le client S3 se connecte comme celui des registres de fraîcheur.
"""

from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path

import pandas as pd
import pytest
from kedro.io import DatasetError

from conftest import REPOSITORY_ROOT

pytest.importorskip("pyarrow")

MODULE = REPOSITORY_ROOT / "template" / "{{package_name}}" / "{% if not ducklake %}files.py{% endif %}"
KEYS = ["SERIES", "ORIGIN", "HORIZON"]
BUCKET = "example-bucket"


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory):
    """Module ``files.py`` du template, chargé sous un nom propre aux tests."""
    # Copie : le nom conditionnel du fichier ne finit pas par `.py`, et aucun cache n'est écrit
    # dans le template
    path = Path(shutil.copyfile(MODULE, tmp_path_factory.mktemp("module") / "template_files.py"))
    spec = importlib.util.spec_from_file_location("template_files", path)
    module = importlib.util.module_from_spec(spec)
    # Enregistrement exigé par `dataclass` sous annotations différées
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    yield module
    del sys.modules[spec.name]


@pytest.fixture
def s3(monkeypatch: pytest.MonkeyPatch):
    """Client S3 simulé ; la connexion des tables se lit dans l'environnement."""
    moto = pytest.importorskip("moto")
    import boto3

    for name, value in {"AWS_ACCESS_KEY_ID": "key", "AWS_SECRET_ACCESS_KEY": "secret", "AWS_SESSION_TOKEN": "",
                        "AWS_S3_ENDPOINT": "s3.amazonaws.com", "AWS_DEFAULT_REGION": "us-east-1"}.items():
        monkeypatch.setenv(name, value)
    with moto.mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        yield client


@pytest.fixture(params=["local", "s3"])
def table(request: pytest.FixtureRequest, files, tmp_path: Path):
    """Table partitionnée par série et par origine, sur chaque stockage."""
    if request.param == "s3":
        request.getfixturevalue("s3")
        location = files.TableLocation("example/forecasts", ("SERIES", "ORIGIN"), BUCKET)
    else:
        location = files.TableLocation(str(tmp_path / "forecasts"), ("SERIES", "ORIGIN"))
    return files.ParquetTable(location)


def _rows(series: str, origin: str, *values: float) -> pd.DataFrame:
    return pd.DataFrame({
        "SERIES": series, "ORIGIN": origin, "HORIZON": range(1, len(values) + 1), "FORECAST": list(values),
    })


def test_an_upsert_replaces_rows_by_key_and_keeps_the_others(table) -> None:
    table.upsert(pd.concat([_rows("S01", "2024-Q1", 1.0, 2.0), _rows("S02", "2024-Q1", 3.0)]), KEYS)
    # Même clé : remplacée ; autre horizon et autre série : conservés
    assert table.upsert(_rows("S01", "2024-Q1", 9.0), KEYS) == 1
    rows = table.read().set_index(KEYS)["FORECAST"].to_dict()
    assert rows == {("S01", "2024-Q1", 1): 9.0, ("S01", "2024-Q1", 2): 2.0, ("S02", "2024-Q1", 1): 3.0}


def test_a_new_origin_adds_a_file_and_keeps_the_former_ones(table) -> None:
    table.upsert(_rows("S01", "2024-Q1", 1.0), KEYS)
    (first,) = table.files()
    table.upsert(_rows("S01", "2024-Q2", 2.0), KEYS)
    assert first in table.files()
    assert [file.rsplit("/", 2)[1:] for file in table.files()] == [["S01", "2024-Q1.parquet"], ["S01", "2024-Q2.parquet"]]


def test_two_series_sharing_a_file_name_both_survive_one_write(table) -> None:
    # `A/B` et `A_B` se normalisent en un même nom de fichier
    table.upsert(pd.concat([_rows("A/B", "2024-Q1", 1.0), _rows("A_B", "2024-Q1", 2.0)]), KEYS)
    assert len(table.files()) == 1
    assert sorted(table.read()["SERIES"]) == ["A/B", "A_B"]


def test_a_table_never_written_is_an_explicit_error(table) -> None:
    assert table.files() == []
    with pytest.raises(FileNotFoundError, match="never written"):
        table.read()


def test_a_failed_local_write_keeps_the_former_file(files, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    table = files.ParquetTable(files.TableLocation(str(tmp_path), ("SERIES", "ORIGIN")))
    table.upsert(_rows("S01", "2024-Q1", 1.0), KEYS)

    def refuse(*args: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(files.os, "replace", refuse)
    with pytest.raises(OSError, match="disk full"):
        table.upsert(_rows("S01", "2024-Q1", 2.0), KEYS)
    # Fichier provisoire ignoré par la lecture
    assert table.read()["FORECAST"].tolist() == [1.0]


def test_the_dataset_accepts_only_the_handle_of_its_table(files, tmp_path: Path) -> None:
    dataset = files.ParquetTableDataset(folder=str(tmp_path / "series"), partition=["series"])
    dataset.save(files.FileTables().table(dataset.designation()))
    with pytest.raises(DatasetError, match="expects the handle"):
        dataset.save(pd.DataFrame())
    with pytest.raises(DatasetError, match="returned for the dataset"):
        dataset.save(files.FileTables().table(files.TableLocation(str(tmp_path / "other"), ("series",))))
