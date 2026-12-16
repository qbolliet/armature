"""Compatibilité des registres de fraîcheur avec ceux que les projets ont en production.

Les registres écrits par armature 0.2.0 passaient par le stockage JSON de ``statflows``
0.4.1. Leur remplaçant doit les relire et les réécrire au caractère près, aux mêmes
chemins :

- sans extra, sur les fichiers de ``tests/golden/registries`` (écrits par la 0.2.0) ;
- avec l'extra ``downloads``, par comparaison directe des deux implémentations : noms de
  fragments, texte écrit, erreurs, arguments de la connexion S3.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pytest

from armature.freshness import FreshnessRegistry, RegistryEntry
from armature.freshness.storage import S3_ENVIRONMENT, JsonLoader, JsonSaver, sanitize_shard
from registry_samples import cursors_registry, scores_registry

GOLDEN = Path(__file__).parent / "golden" / "registries"
SAMPLES = {"scores": scores_registry, "cursors": cursors_registry}

# Clés de fragment : valeurs ordinaires, séparateurs, points, accents, vides, non textuelles
SHARD_KEYS: List[Any] = [
    "E2017", "north", "a b", "a/b", "a\\b", "a|b", "a@b:c", "a.b", "a-b_c", "..", ".", ".json", "..a.b",
    "", " ", "\t", "\n", "é", "Ωmega", "日本", "a'b\"c", "%20", "{x}", "*?", "CON", "x" * 300, 2017, 0.5, None, True,
    ("a", 1), "DF@SRC(1.0)/M.A.B+C", "̈", "a\u00a0b",
]


def _text(content: bytes) -> str:
    """Contenu textuel, fins de ligne normalisées (écriture locale en mode texte sous Windows)."""
    return content.replace(b"\r\n", b"\n").decode("utf-8")


def _golden() -> Dict[str, str]:
    """Texte de chaque fichier de référence, par chemin relatif."""
    return {path.relative_to(GOLDEN).as_posix(): _text(path.read_bytes()) for path in GOLDEN.rglob("*.json")}


def _touch_every_entry(registry: FreshnessRegistry) -> List[RegistryEntry]:
    """Relit toutes les entrées et les réenregistre telles quelles."""
    entries = list(registry.iter_entries())
    for entry in entries:
        registry.upsert(entry)
    return entries


# ── Fichiers écrits par armature 0.2.0 ────────────────────────────────────────


def test_golden_registries_cover_the_samples() -> None:
    assert sorted(_golden()) == [
        "project/state/cursors/scores.json",
        "project/state/scores/E2017/a_b_c_d.json",
        "project/state/scores/E2017/r_gion-nord.json",
        "project/state/scores/E2022/_default.json",
        "project/state/scores/E2022/hidden.json",
    ]


def test_written_registries_equal_the_former_ones(tmp_path: Path) -> None:
    for build in SAMPLES.values():
        build(None, f"{tmp_path.as_posix()}/").save()
    written = {path.relative_to(tmp_path).as_posix(): _text(path.read_bytes()) for path in tmp_path.rglob("*.json")}
    assert written == _golden()


def test_former_registries_are_rewritten_identically(tmp_path: Path) -> None:
    for relative, text in _golden().items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    for build in SAMPLES.values():
        sample = build(None, f"{tmp_path.as_posix()}/")
        registry = FreshnessRegistry(sample.path_template, None, sample.step, sample.shard_of)
        assert _touch_every_entry(registry) and registry.save()
    rewritten = {path.relative_to(tmp_path).as_posix(): _text(path.read_bytes()) for path in tmp_path.rglob("*.json")}
    assert rewritten == _golden()


def test_former_registries_are_rewritten_identically_on_s3(s3_bucket: str, s3_client) -> None:
    for relative, text in _golden().items():
        s3_client.put_object(Bucket=s3_bucket, Key=relative, Body=text.encode("utf-8"))
    for build in SAMPLES.values():
        sample = build(s3_bucket)
        registry = FreshnessRegistry(sample.path_template, s3_bucket, sample.step, sample.shard_of)
        assert _touch_every_entry(registry) and registry.save()
    keys = [item["Key"] for item in s3_client.list_objects_v2(Bucket=s3_bucket)["Contents"]]
    # Comparaison à l'octet : un PUT n'écrit aucune fin de ligne propre à la plateforme
    assert {key: s3_client.get_object(Bucket=s3_bucket, Key=key)["Body"].read().decode("utf-8") for key in keys} == _golden()


# ── Comparaison directe avec statflows ────────────────────────────────────────


@pytest.mark.downloads
@pytest.mark.parametrize("key", SHARD_KEYS, ids=repr)
def test_shard_names_equal_those_of_statflows(key: Any) -> None:
    from statflows.core.registry import sanitize_shard as reference

    assert sanitize_shard(key) == reference(key)


@pytest.mark.downloads
def test_texts_equal_those_of_statflows(tmp_path: Path, s3_bucket: str, s3_client) -> None:
    from statflows.storage.json import Loader, Saver

    for name, build in SAMPLES.items():
        for bucket in (None, s3_bucket):
            texts = []
            for side, storage in (("old", {"loader": Loader(), "saver": Saver()}), ("new", {})):
                prefix = f"{side}/{name}/" if bucket else f"{tmp_path.as_posix()}/{side}/{name}/"
                paths = build(bucket, prefix, **storage).save()
                read = (lambda p: s3_client.get_object(Bucket=bucket, Key=p)["Body"].read()) if bucket else (
                    lambda p: Path(p).read_bytes()
                )
                texts.append({path[len(prefix):]: read(path) for path in paths})
            assert texts[0] == texts[1] and texts[0]


@pytest.mark.downloads
@pytest.mark.parametrize("missing", [None, *S3_ENVIRONMENT.values()])
@pytest.mark.parametrize(
    "options",
    [
        {},
        {"aws_access_key_id": "k", "aws_secret_access_key": "s"},
        {"aws_access_key_id": "k", "aws_secret_access_key": "s", "aws_session_token": "t", "endpoint_url": "http://h:1"},
        {"endpoint_url": None, "verify": True},
    ],
    ids=["environment", "keys", "everything", "verify"],
)
def test_s3_connections_equal_those_of_statflows(
    monkeypatch: pytest.MonkeyPatch, aws_env: None, options: Dict[str, Any], missing: str | None
) -> None:
    from statflows.storage.json import Loader, Saver

    calls: List[Any] = []

    class _Client:
        """Client factice : un document lu, une écriture sans effet."""

        def get_object(self, **kwargs: Any) -> Dict[str, Any]:
            import io

            return {"Body": io.BytesIO(b"{}")}

        def put_object(self, **kwargs: Any) -> None:
            calls.append(kwargs)

    monkeypatch.setattr("boto3.client", lambda *args, **kwargs: calls.append((args, kwargs)) or _Client())
    if missing:
        monkeypatch.delenv(missing)

    def outcome(action: Any) -> Any:
        """Appels reçus par boto3, ou type et texte de l'erreur."""
        calls.clear()
        try:
            action()
        except Exception as exc:  # noqa: BLE001 - l'erreur fait partie du comportement comparé
            return type(exc), str(exc)
        return list(calls)

    def load(loader: Any) -> Any:
        return lambda: loader.load("a/b.json", bucket="bucket", missing_ok=True, **options)

    def save(saver: Any) -> Any:
        return lambda: saver.save("a/b.json", {"é": 1}, bucket="bucket", indent=2, ensure_ascii=False, **options)

    assert outcome(load(JsonLoader())) == outcome(load(Loader()))
    assert outcome(save(JsonSaver())) == outcome(save(Saver()))
