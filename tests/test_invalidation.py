"""Invalidation des empreintes de fraîcheur d'un projet fictif (``armature.kedro.invalidation``).

Le projet déclare deux étapes : ``fit`` (unités par édition et région, une empreinte par
indicateur, qualifiée par l'échantillon ``train`` / ``test``) et ``prepare`` (une seule
empreinte, unités par édition). Les registres sont des fichiers locaux ; la commande
``kedro <ns> invalidate-freshness`` est exercée avec un contexte Kedro simulé.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from armature.freshness import (
    ForceSpec,
    FreshnessRegistry,
    RegistryEntry,
    ScopeFilter,
    Unit,
    units_to_compute,
)
from armature.freshness.cursors import cursor_unit
from armature.kedro.invalidation import (
    InvalidableStep,
    Invalidation,
    InvalidationOutcome,
    invalidate,
)

T0 = datetime(2026, 9, 1, tzinfo=timezone.utc)
SCOPE_FILTERS = (
    ScopeFilter("regions", ("region",)),
    ScopeFilter("editions", ("edition",)),
)
INVALIDATION = Invalidation(
    steps=(
        InvalidableStep("fit", frozenset({"edition", "region"}), lambda params: tuple(params["fit"]["INDICATORS"])),
        InvalidableStep("prepare", frozenset({"edition"})),
    ),
    scope_filters=SCOPE_FILTERS,
    qualifiers=lambda: ("train", "test"),
)
PARAMETERS = {"fit": {"INDICATORS": ["R2", "MAE"]}}
# Empreintes qualifiées par échantillon, comme celles enregistrées par l'étape `fit`
REQUESTED = {"R2/train": "r", "R2/test": "s", "MAE/train": "m"}
NORTH = Unit.of(edition="E2022", region="north")
SOUTH = Unit.of(edition="E2022", region="south")


def _registry(root: Path, step: str = "fit") -> FreshnessRegistry:
    return FreshnessRegistry(
        f"{root.as_posix()}/state/{step}/{{edition}}.json", None, step, shard_of=lambda unit: unit.key
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """Registre `fit` enregistré, portant les régions nord et sud."""
    registry = _registry(tmp_path)
    for unit in (NORTH, SOUTH):
        registry.upsert(RegistryEntry(unit, T0, T0, dict(REQUESTED), "first"))
    registry.save()
    return tmp_path


def _load(root: Path):
    return lambda name: _registry(root, name.removeprefix("state."))


def _stale(root: Path):
    return set(units_to_compute([NORTH, SOUTH], _registry(root), {}, REQUESTED, ForceSpec(), step="fit"))


def _invalidate(root: Path, step: str = "fit", **kwargs):
    return invalidate(INVALIDATION, step, load=_load(root), parameters=PARAMETERS, **kwargs)


def test_invalidation_is_persisted_and_the_next_pass_recomputes(root: Path) -> None:
    outcome = _invalidate(root, names=["R2"], scope={"regions": "north"})
    assert outcome.units == (NORTH,) and not outcome.dry_run
    assert _stale(root) == {NORTH}


def test_plain_name_invalidates_every_qualifier_qualified_name_only_one(root: Path) -> None:
    _invalidate(root, names=["R2/test"], scope={"regions": "north"})
    assert set(_registry(root).get(NORTH).fingerprints) == {"R2/train", "MAE/train"}
    _invalidate(root, names=["R2"])
    assert set(_registry(root).get(SOUTH).fingerprints) == {"MAE/train"}


def test_dry_run_writes_nothing(root: Path) -> None:
    outcome = _invalidate(root, names=["R2"], dry_run=True)
    assert set(outcome.units) == {NORTH, SOUTH} and outcome.dry_run
    assert _stale(root) == set()


def test_without_names_every_fingerprint_is_invalidated(root: Path) -> None:
    _invalidate(root)
    assert _stale(root) == {NORTH, SOUTH}
    assert _registry(root).get(SOUTH).fingerprints == {}


@pytest.mark.parametrize(
    ("step", "kwargs", "match"),
    [
        ("fit", {"names": ["R3"]}, "Unknown name"),
        ("fit", {"names": ["R2/valid"]}, "Unknown name"),
        ("prepare", {"names": ["R2"]}, "Unknown name"),
        ("prepare", {"scope": {"regions": "north"}}, "does not apply"),
        ("fit", {"scope": {"countries": "FR"}}, "Unknown scope filter"),
        ("score", {}, "Unknown step"),
    ],
)
def test_invalid_names_filters_and_steps_write_nothing(root: Path, step, kwargs, match) -> None:
    with pytest.raises(ValueError, match=match):
        _invalidate(root, step, **kwargs)
    assert _stale(root) == set()


def test_names_and_filters_are_parsed_with_both_separators(root: Path) -> None:
    assert INVALIDATION.resolve_names("fit", ["R2", "MAE/train"], PARAMETERS) == {"R2", "MAE/train"}
    scope = INVALIDATION.build_scope("fit", {"regions": "north;south", "editions": "E2021,E2022"})
    assert scope.scope_values("regions") == ("north", "south")
    assert scope.scope_values("editions") == ("E2021", "E2022")
    assert INVALIDATION.step("prepare").known_names(PARAMETERS) == ("prepare",)


def test_names_are_read_only_when_requested() -> None:
    def _no_names(params):
        raise AssertionError("names read without a request")

    lazy = Invalidation((InvalidableStep("fit", frozenset({"edition"}), _no_names),), qualifiers=_no_names)
    assert lazy.resolve_names("fit", [], {}) is None


def test_reset_cursor_invalidates_the_cursors_of_the_step(tmp_path: Path) -> None:
    def _cursors_registry() -> FreshnessRegistry:
        return FreshnessRegistry(
            f"{tmp_path.as_posix()}/cursors/{{step}}.json", None, "cursors", shard_of=lambda unit: unit.get("step")
        )

    registry = _cursors_registry()
    for step in ("fit", "prepare"):
        unit = cursor_unit(step, "lake", "s1")
        registry.upsert(RegistryEntry(unit, T0, fingerprints={}, reason="changes", extra={"snapshot": 3, "fingerprint": "f"}))
    registry.save()

    outcome = invalidate(INVALIDATION, "fit", load=lambda name: _cursors_registry(), reset_cursor=True)
    assert outcome.cursors and [unit.get("step") for unit in outcome.units] == ["fit"]
    # Instantané lu conservé, empreinte remplacée, autre étape intacte
    reread = _cursors_registry()
    assert reread.get(cursor_unit("fit", "lake", "s1")).extra == {"snapshot": 3, "fingerprint": "invalidated"}
    assert reread.get(cursor_unit("prepare", "lake", "s1")).extra["fingerprint"] == "f"


def test_outcome_lines_announce_the_recomputation() -> None:
    units = tuple(Unit.of(edition="E2022", region=f"r{index:02d}") for index in range(22))
    lines = InvalidationOutcome("fit", units).lines()
    assert lines[0].startswith("22 unité(s) invalidée(s) pour l'étape 'fit' : ") and lines[0].endswith("(+2)")
    assert lines[1] == "Elles seront recalculées à la prochaine exécution de l'étape 'fit'."
    assert InvalidationOutcome("fit", units, dry_run=True).lines()[0].startswith("[aperçu, rien n'est écrit] ")
    cursors = InvalidationOutcome("fit", (Unit.of(step="fit", catalog="lake", schema="s1"),), cursors=True)
    assert cursors.lines() == ["1 curseur(s) réinitialisé(s) pour l'étape 'fit' : s1"]


# ──────────────────────────────────────────────────────────────────────
# Commande `kedro <ns> invalidate-freshness`
# ──────────────────────────────────────────────────────────────────────


@pytest.fixture
def command(root: Path, monkeypatch: pytest.MonkeyPatch):
    """Commande du projet fictif, sur un contexte Kedro simulé lisant les registres locaux."""
    import armature.kedro.cli as cli_module

    context = SimpleNamespace(
        config_loader={"parameters": PARAMETERS}, catalog=SimpleNamespace(load=_load(root))
    )

    @contextmanager
    def _context(env):
        yield env or "local", context

    monkeypatch.setattr(cli_module, "_project_context", _context)
    return cli_module.make_cli("demo", invalidation=INVALIDATION)


def test_the_command_declares_one_option_per_scope_filter(command) -> None:
    options = {
        option for param in command.commands["demo"].commands["invalidate-freshness"].params for option in param.opts
    }
    assert {"--step", "--metrics", "--regions", "--editions", "--dry-run", "--reset-cursor", "--env"} <= options


def test_the_command_invalidates_and_reports(root: Path, command) -> None:
    result = CliRunner().invoke(
        command, ["demo", "invalidate-freshness", "--step", "fit", "--metrics", "R2", "--regions", "north"]
    )
    assert result.exit_code == 0, result.output
    assert "1 unité(s) invalidée(s) pour l'étape 'fit' : " in result.output
    assert _stale(root) == {NORTH}


def test_the_command_exits_with_2_on_an_invalid_argument(root: Path, command) -> None:
    result = CliRunner().invoke(command, ["demo", "invalidate-freshness", "--step", "prepare", "--regions", "north"])
    assert result.exit_code == 2 and "does not apply" in result.output
    unknown = CliRunner().invoke(command, ["demo", "invalidate-freshness", "--step", "score"])
    assert unknown.exit_code == 2
    assert _stale(root) == set()
