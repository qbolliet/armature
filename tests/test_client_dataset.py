"""Dataset des fabriques de clients d'API : secrets écartés ou masqués, lecture seule."""

from __future__ import annotations

import pickle

import pytest
from kedro.io import DatasetError

# Tests propres à l'extra `downloads`
pytestmark = pytest.mark.downloads


def test_client_factory_dataset_drops_empty_secrets_and_never_describes_them() -> None:
    from statflows import ClientFactory

    from armature.kedro.datasets import ClientFactoryDataset

    dataset = ClientFactoryDataset(
        factory="collections.OrderedDict", options={"a": 1},
        credentials={"subscription_key": "secret", "token": ""},
    )
    factory = dataset.load()
    assert isinstance(factory, ClientFactory)
    assert dict(factory()) == {"a": 1, "subscription_key": "secret"}
    assert "secret" not in repr(factory) and "secret" not in str(dataset._describe())
    assert pickle.loads(pickle.dumps(factory))() == factory()
    with pytest.raises(DatasetError):
        dataset.save(factory)
