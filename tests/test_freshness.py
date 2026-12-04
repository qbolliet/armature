"""Tests du module générique de fraîcheur ``armature.freshness``.

Couvre l'empreinte méthodologique, les unités, le forçage (séparateurs, priorité
de l'environnement, filtres de périmètre déclarés par le projet), la décision
``units_to_compute`` (priorités first > forced > new_data > fingerprint), le
registre fragmenté (chargement paresseux, écriture des seuls fragments modifiés,
lecture récursive locale et S3) et l'invalidation des empreintes.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict

import pytest

from armature.freshness import (
    ForceSpec,
    FreshnessRegistry,
    RegistryEntry,
    ScopeFilter,
    Unit,
    UnitPlan,
    fingerprint,
    parse_force_list,
    parse_instant,
    plan_metrics,
    units_to_compute,
)

# Instants de référence
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
T1 = T0 + timedelta(days=1)
T2 = T0 + timedelta(days=2)

# Empreintes demandées de référence
REQUESTED = {"mean": "h1", "spread": "c1"}

# Unités de référence : édition x région x item (code hiérarchique)
NORTH = Unit.of(edition="E2022", region="north", item="280530")
SOUTH = Unit.of(edition="E2022", region="south", item="854140")
# Unité d'une étape calculée par publication entière (sans région ni item)
RELEASE = Unit.of(release="E2017")

# Filtres de périmètre déclarés par un projet fictif
SCOPE_FILTERS = (
    ScopeFilter("regions", ("region",)),
    ScopeFilter("items", ("item",), by_prefix=True),
    ScopeFilter("periods", ("period", "year")),
    ScopeFilter("editions", ("edition", "release")),
)


# Fonction de construction d'un forçage sur les filtres du projet fictif
def _force(**kwargs) -> ForceSpec:
    """Build a forcing scoped by the fictitious project filters."""
    return ForceSpec.of(SCOPE_FILTERS, **kwargs)


# Fonction de construction d'un registre local fragmenté par édition et région
def _registry(tmp_path: Path) -> FreshnessRegistry:
    """Build a registry fragmented by edition and region under ``tmp_path``."""
    return FreshnessRegistry(
        f"{tmp_path.as_posix()}/state/{{edition}}/{{region}}.json",
        None,
        "scores",
        shard_of=lambda unit: f"{unit.get('edition')}/{unit.get('region')}",
    )


# Fonction de construction d'une entrée calculée
def _entry(unit: Unit, fingerprints: Dict[str, str] = REQUESTED, watermark=T0, computed=T1) -> RegistryEntry:
    """Build a computed entry."""
    return RegistryEntry(unit, computed, watermark, dict(fingerprints), "new_data")


# ──────────────────────────────────────────────────────────────────────
# Empreinte et unités
# ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "left, right, equal",
    [
        (("mean", {"a": 1, "b": 2}), ("mean", {"b": 2, "a": 1}), True),
        (("mean", {"a": 1}), ("mean", {"a": 2}), False),
        (("mean", {"a": 1}), ("spread", {"a": 1}), False),
        (("mean", {"a": [1, 2]}), ("mean", {"a": [1, 2]}), True),
    ],
)
def test_fingerprint_stability_and_sensitivity(left, right, equal) -> None:
    assert (fingerprint(*left) == fingerprint(*right)) is equal
    assert len(fingerprint(*left)) == 16


def test_unit_hash_key_and_roundtrip() -> None:
    assert NORTH == Unit.of(edition="E2022", region="north", item="280530")
    assert len({NORTH, Unit.from_mapping(NORTH.as_dict())}) == 1
    assert NORTH.key == "E2022|north|280530"
    assert Unit.of(year=2020).get("year") == "2020"
    with pytest.raises(ValueError):
        Unit.of()


def test_entry_json_roundtrip_keeps_extra_at_top_level() -> None:
    entry = RegistryEntry(RELEASE, T1, T0, {"estimation": "x"}, "forced",
                          {"fit_id": "f", "years_written": [2017]})
    payload = entry.to_json()
    assert payload["fit_id"] == "f" and "extra" not in payload
    assert RegistryEntry.from_json(payload) == entry


# ──────────────────────────────────────────────────────────────────────
# Forçage
# ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "value, expected",
    [
        ("north,south", ("north", "south")),
        ("north;south", ("north", "south")),
        (" north ; south , east ", ("north", "south", "east")),
        (["north", "south;east"], ("north", "south", "east")),
        (2020, ("2020",)),
        ("", ()),
        (None, ()),
        ("north,north", ("north",)),
    ],
)
def test_parse_force_list(value, expected) -> None:
    assert parse_force_list(value) == expected


def test_force_spec_from_runtime_reads_yaml_and_env_overrides() -> None:
    runtime = {
        "runtime": {
            "FORCE_STEPS": "scores",
            "FORCE_METRICS": "",
            "FORCE_SCOPE": {"REGIONS": "south", "ITEMS": "", "PERIODS": "", "EDITIONS": ""},
        }
    }
    spec = ForceSpec.from_runtime(
        runtime, environ={"FORCE_REGIONS": "north;east", "FORCE_STEPS": " "}, scope_filters=SCOPE_FILTERS
    )
    assert spec.steps == {"scores"}
    assert spec.scope_values("regions") == ("north", "east")
    # Paramètres internes acceptés tels quels (sans clé racine « runtime »)
    assert ForceSpec.from_runtime({"FORCE_STEPS": "ALL"}, environ={}, scope_filters=SCOPE_FILTERS).steps == {"all"}
    assert ForceSpec.from_runtime(None, environ={}, scope_filters=SCOPE_FILTERS).is_empty


def test_scope_filters_are_declared_by_the_project() -> None:
    regions, items = SCOPE_FILTERS[0], SCOPE_FILTERS[1]
    assert (regions.parameter, regions.variable) == ("REGIONS", "FORCE_REGIONS")
    # Correspondance exacte, ou par préfixe pour un code hiérarchique
    assert regions.matches("north", ("north",)) and not regions.matches("northeast", ("north",))
    assert items.matches("854140", ("85",)) and not items.matches("280530", ("85",))
    # Nom vide ou réservé aux étapes, métriques et méthodes : refusé
    for name in ("", "steps", "metrics", "methods"):
        with pytest.raises(ValueError):
            ScopeFilter(name, ("dimension",))
    # Filtre non déclaré, ou valeurs données comme une chaîne : refusé
    with pytest.raises(ValueError, match="Unknown scope filter"):
        _force(countries=("north",))
    with pytest.raises(TypeError):
        _force(regions="north")
    # Filtres vides écartés : deux forçages équivalents sont égaux
    assert _force(regions=(), items=()) == ForceSpec()
    assert _force().scope_values("regions") == ()


@pytest.mark.parametrize(
    "spec, step, unit, expected",
    [
        (ForceSpec(steps=frozenset({"all"})), "trend", RELEASE, True),
        (ForceSpec(steps=frozenset({"scores"})), "trend", RELEASE, False),
        (_force(steps=frozenset({"scores"}), regions=("north",)), "scores", NORTH, True),
        (_force(steps=frozenset({"scores"}), regions=("north",)), "scores", SOUTH, False),
        (_force(steps=frozenset({"scores"}), items=("85",)), "scores", SOUTH, True),
        (_force(steps=frozenset({"scores"}), items=("85",)), "scores", NORTH, False),
        # Dimension absente de l'unité : filtre ignoré (l'étape recalcule la publication entière)
        (_force(steps=frozenset({"estimation"}), periods=("2020",)), "estimation", RELEASE, True),
        (_force(steps=frozenset({"estimation"}), editions=("E2022",)), "estimation", RELEASE, False),
        (_force(steps=frozenset({"scores"}), editions=("E2022",)), "scores", NORTH, True),
    ],
)
def test_force_spec_covers(spec, step, unit, expected) -> None:
    assert spec.covers(step, unit, REQUESTED) is expected


def test_force_metrics_alone_forces_steps_computing_them() -> None:
    spec = ForceSpec(metrics=("mean",))
    assert spec.forces_step("scores", REQUESTED)
    assert not spec.forces_step("trend", {"peak": "s"})
    assert spec.names_for(REQUESTED) == {"mean"}
    # Étape forcée sans nom correspondant : toutes les métriques demandées
    assert ForceSpec(steps=frozenset({"all"}), metrics=("mean",)).names_for({"peak": "s"}) == {"peak"}


def test_force_describe() -> None:
    spec = _force(steps=frozenset({"scores"}), metrics=("mean",), regions=("north",))
    assert spec.describe() == "steps=scores;metrics=mean;regions=north"
    # Filtres dans l'ordre de leur déclaration, quel que soit l'ordre des arguments
    assert _force(items=("85",), regions=("north",)).describe() == "regions=north;items=85"
    assert ForceSpec().describe() == ""


# ──────────────────────────────────────────────────────────────────────
# Décision
# ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "case, entry, upstream, force, expected",
    [
        ("jamais calculé", None, T0, ForceSpec(), UnitPlan("first", frozenset(REQUESTED))),
        ("passe démarrée jamais terminée",
         RegistryEntry(NORTH, None, None, {}, "first"), T0, ForceSpec(),
         UnitPlan("first", frozenset(REQUESTED))),
        ("à jour", _entry(NORTH), T0, ForceSpec(), None),
        ("amont plus récent", _entry(NORTH), T2, ForceSpec(), UnitPlan("new_data", frozenset(REQUESTED))),
        ("amont inconnu", _entry(NORTH), None, ForceSpec(), None),
        ("métrique ajoutée", _entry(NORTH, {"mean": "h1"}), T0, ForceSpec(),
         UnitPlan("fingerprint", frozenset({"spread"}))),
        ("paramètre modifié", _entry(NORTH, {"mean": "h0", "spread": "c1"}), T0, ForceSpec(),
         UnitPlan("fingerprint", frozenset({"mean"}))),
        ("métrique retirée seulement", _entry(NORTH, {**REQUESTED, "OLD": "o"}), T0, ForceSpec(), None),
        ("forçage par étape", _entry(NORTH), T0, ForceSpec(steps=frozenset({"scores"})),
         UnitPlan("forced", frozenset(REQUESTED))),
        ("forçage d'une métrique", _entry(NORTH), T0, ForceSpec(metrics=("mean",)),
         UnitPlan("forced", frozenset({"mean"}))),
        ("forcé l'emporte sur new_data", _entry(NORTH), T2, ForceSpec(steps=frozenset({"all"})),
         UnitPlan("forced", frozenset(REQUESTED))),
        ("new_data l'emporte sur fingerprint", _entry(NORTH, {}), T2, ForceSpec(),
         UnitPlan("new_data", frozenset(REQUESTED))),
        ("first l'emporte sur forcé", None, T0, ForceSpec(steps=frozenset({"all"})),
         UnitPlan("first", frozenset(REQUESTED))),
    ],
)
def test_units_to_compute_priorities(tmp_path: Path, case, entry, upstream, force, expected) -> None:
    registry = _registry(tmp_path)
    if entry is not None:
        registry.upsert(entry)
    plans = units_to_compute([NORTH], registry, {NORTH: upstream}, REQUESTED, force, step="scores")
    assert plans.get(NORTH) == expected, case


def test_units_to_compute_custom_new_data_rule(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    registry.upsert(_entry(NORTH))
    plans = units_to_compute(
        [NORTH], registry, {}, REQUESTED, ForceSpec(), step="scores",
        is_new_data=lambda unit, entry, watermark: entry.extra.get("resume", True),
    )
    assert plans[NORTH].reason == "new_data"


# ──────────────────────────────────────────────────────────────────────
# Registre fragmenté
# ──────────────────────────────────────────────────────────────────────


def test_registry_save_writes_v2_fragments_and_reloads(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    registry.upsert(_entry(NORTH))
    written = registry.save()
    assert written == [f"{tmp_path.as_posix()}/state/E2022/north.json"]
    document = json.loads(Path(written[0]).read_text(encoding="utf-8"))
    assert document["schema_version"] == 2
    assert document["step"] == "scores" and document["fragment"] == "E2022/north"
    assert document["entries"]["E2022|north|280530"]["unit"]["region"] == "north"
    # Relecture par une autre instance
    assert _registry(tmp_path).get(NORTH) == _entry(NORTH)
    # Rien de modifié : aucun fragment réécrit
    assert registry.save() == []


def test_registry_lazy_loading_reads_only_touched_fragments(tmp_path: Path) -> None:
    first = _registry(tmp_path)
    first.upsert(_entry(NORTH))
    first.upsert(_entry(SOUTH))
    first.save()
    second = _registry(tmp_path)
    second.get(NORTH)
    assert second.loaded_paths == [f"{tmp_path.as_posix()}/state/E2022/north.json"]


def test_registry_parallel_pods_on_disjoint_fragments_keep_all_entries(tmp_path: Path) -> None:
    # Deux pods chargent l'état initial, puis écrivent chacun leur fragment
    pod_a, pod_b = _registry(tmp_path), _registry(tmp_path)
    pod_a.upsert(_entry(NORTH))
    pod_b.upsert(_entry(SOUTH))
    pod_b.save()
    pod_a.save()
    reader = _registry(tmp_path)
    assert {entry.unit for entry in reader.iter_entries()} == {NORTH, SOUTH}


def test_registry_upsert_preserves_other_entries_of_the_fragment(tmp_path: Path) -> None:
    other = Unit.of(edition="E2022", region="north", item="854140")
    first = _registry(tmp_path)
    first.upsert(_entry(NORTH))
    first.save()
    second = _registry(tmp_path)
    second.upsert(_entry(other))
    second.save()
    assert _registry(tmp_path).get(NORTH) is not None


def test_iter_entries_lists_fragments_recursively_and_ignores_foreign_files(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    registry.upsert(_entry(NORTH))
    registry.upsert(_entry(Unit.of(edition="E2017", region="south", item="01")))
    registry.save()
    (tmp_path / "state" / "notes.json").write_text("{}", encoding="utf-8")
    assert len(list(_registry(tmp_path).iter_entries())) == 2


def test_iter_entries_on_s3(s3_bucket: str) -> None:
    template = "project/state/scores/{edition}/{region}.json"
    registry = FreshnessRegistry(template, s3_bucket, "scores", lambda unit: unit.key)
    registry.upsert(_entry(NORTH))
    registry.upsert(_entry(SOUTH))
    registry.save()
    reader = FreshnessRegistry(template, s3_bucket, "scores", lambda unit: unit.key)
    assert {entry.unit for entry in reader.iter_entries()} == {NORTH, SOUTH}
    assert reader.get(NORTH).fingerprints == REQUESTED


def test_path_of_requires_template_dimensions(tmp_path: Path) -> None:
    with pytest.raises(KeyError):
        _registry(tmp_path).path_of(RELEASE)


# ──────────────────────────────────────────────────────────────────────
# Métriques et lecture aval
# ──────────────────────────────────────────────────────────────────────


def test_plan_metrics_counts_every_reason() -> None:
    plans = {
        NORTH: UnitPlan("first", frozenset()),
        SOUTH: UnitPlan("forced", frozenset()),
    }
    metrics = plan_metrics(plans, n_candidates=5)
    assert metrics["freshness/units_planned"] == 2.0
    assert metrics["freshness/units_first"] == metrics["freshness/units_forced"] == 1.0
    assert metrics["freshness/units_new_data"] == metrics["freshness/units_fingerprint"] == 0.0
    assert metrics["freshness/units_candidates"] == 5.0


def test_parse_instant_naive_is_utc() -> None:
    assert parse_instant("2026-01-01T00:00:00") == T0


# ──────────────────────────────────────────────────────────────────────
# Invalidation des empreintes (procédure après correction d'une formule)
# ──────────────────────────────────────────────────────────────────────


def _saved_registry(tmp_path: Path) -> FreshnessRegistry:
    """Registry holding NORTH and SOUTH, both fresh, saved to disk."""
    registry = _registry(tmp_path)
    registry.upsert(_entry(NORTH))
    registry.upsert(_entry(SOUTH))
    registry.save()
    return _registry(tmp_path)


@pytest.mark.parametrize(
    "names, scope, expected_units, expected_plan",
    [
        ({"mean"}, None, {NORTH, SOUTH}, UnitPlan("fingerprint", frozenset({"mean"}))),
        (None, None, {NORTH, SOUTH}, UnitPlan("fingerprint", frozenset(REQUESTED))),
        ({"mean"}, _force(regions=("north",)), {NORTH}, UnitPlan("fingerprint", frozenset({"mean"}))),
        ({"mean"}, _force(items=("85",)), {SOUTH}, UnitPlan("fingerprint", frozenset({"mean"}))),
        ({"UNKNOWN"}, None, set(), None),
    ],
)
def test_invalidate_then_next_pass_recomputes_only_invalidated_units(
    tmp_path: Path, names, scope, expected_units, expected_plan
) -> None:
    registry = _saved_registry(tmp_path)
    invalidated = registry.invalidate(names, scope)
    assert set(invalidated) == expected_units
    registry.save()
    # Prochaine passe (registre relu) : seules les unités invalidées sont recalculées
    plans = units_to_compute([NORTH, SOUTH], _registry(tmp_path), {NORTH: T0, SOUTH: T0}, REQUESTED,
                             ForceSpec(), step="scores")
    assert set(plans) == expected_units
    assert all(plan == expected_plan for plan in plans.values())


def test_invalidate_keeps_history_of_the_unit(tmp_path: Path) -> None:
    registry = _saved_registry(tmp_path)
    registry.invalidate({"mean"})
    registry.save()
    entry = _registry(tmp_path).get(NORTH)
    assert entry.last_computed == T1 and entry.upstream_watermark == T0
    assert entry.fingerprints == {"spread": "c1"}


def test_invalidate_without_save_writes_nothing(tmp_path: Path) -> None:
    registry = _saved_registry(tmp_path)
    assert registry.invalidate({"mean"})
    # Aperçu : rien n'est persisté sans save()
    assert _registry(tmp_path).get(NORTH).fingerprints == REQUESTED


def test_invalidation_survives_a_failed_run(tmp_path: Path) -> None:
    registry = _saved_registry(tmp_path)
    registry.invalidate({"mean"}, _force(regions=("north",)))
    registry.save()
    # Exécution échouée : rien n'est enregistré, la passe suivante reprend NORTH
    for _ in range(2):
        plans = units_to_compute([NORTH, SOUTH], _registry(tmp_path), {}, REQUESTED, ForceSpec(), step="scores")
        assert set(plans) == {NORTH}


def test_invalidated_reason_cascades_downstream(tmp_path: Path) -> None:
    registry = _saved_registry(tmp_path)
    registry.invalidate({"mean"})
    registry.save()
    registry = _registry(tmp_path)
    plans = units_to_compute([NORTH, SOUTH], registry, {}, REQUESTED, ForceSpec(), step="scores")
    for unit, plan in plans.items():
        registry.upsert(RegistryEntry(unit, T2, T0, dict(REQUESTED), plan.reason))
    registry.save()
    assert [entry.reason for entry in _registry(tmp_path).iter_entries()] == ["fingerprint", "fingerprint"]


def test_invalidate_single_fragment_registry(tmp_path: Path) -> None:
    unit = Unit.of(scope="global")
    path = tmp_path / "summary.json"
    registry = FreshnessRegistry(path, None, "summary", lambda _: "global")
    registry.upsert(RegistryEntry(unit, T1, T0, {"summary": "s"}, "new_data"))
    registry.save()
    registry = FreshnessRegistry(path, None, "summary", lambda _: "global")
    assert registry.invalidate() == [unit]
    registry.save()
    assert FreshnessRegistry(path, None, "summary", lambda _: "global").get(unit).fingerprints == {}
