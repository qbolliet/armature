"""Dataset des registres de fraîcheur : aller-retour local, identité du registre rendu, options S3."""

from __future__ import annotations

from pathlib import Path

import pytest
from kedro.io import DatasetError

from armature.freshness import FreshnessRegistry, RegistryEntry, Unit, utc_now
from armature.kedro.registry_dataset import FreshnessRegistryDataset, s3_storage_options, template_fields


def test_registry_dataset_round_trip(tmp_path: Path) -> None:
    template = (tmp_path / "state" / "{edition}" / "{region}.json").as_posix()
    dataset = FreshnessRegistryDataset(path_template=template, step="fit")
    registry = dataset.load()
    assert isinstance(registry, FreshnessRegistry)
    unit = Unit.of(edition="E2017", region="north", item="01")
    assert registry.shard_of(unit) == "E2017/north"
    registry.upsert(RegistryEntry(unit, utc_now(), fingerprints={"R2": "abc"}))
    dataset.save(registry)
    assert (tmp_path / "state" / "E2017" / "north.json").exists()
    # Rechargement : nouvelle instance, entrée relue depuis le fragment
    assert dataset.load().get(unit).fingerprints == {"R2": "abc"}


def test_registry_dataset_refuses_another_registry(tmp_path: Path) -> None:
    dataset = FreshnessRegistryDataset(path_template="a/{edition}.json", step="prepare")
    other = FreshnessRegistryDataset(path_template="b/{edition}.json", step="prepare").load()
    with pytest.raises(DatasetError, match="returned for the dataset"):
        dataset.save(other)
    with pytest.raises(DatasetError, match="expects a FreshnessRegistry"):
        dataset.save({})


def test_s3_storage_options_and_template_fields() -> None:
    assert s3_storage_options({"endpoint": "https://s3.example", "access_key_id": "k",
                               "secret_access_key": "s", "session_token": "t"}) == {
        "aws_access_key_id": "k", "aws_secret_access_key": "s", "aws_session_token": "t",
        "endpoint_url": "https://s3.example",
    }
    assert s3_storage_options(None) is None
    assert template_fields("example/state/scores/{TIME_PERIOD}.json") == ["TIME_PERIOD"]
    assert template_fields("single.json") == []
