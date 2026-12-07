"""Invalidation of the fingerprints of a freshness registry (recomputation at the next run).

Procedure to follow after **fixing the implementation** of a methodological
name (a metric, a method, a step). The methodological fingerprints only hold
the name and the configuration parameters, never the code: a formula fix does
not show by itself, it must be signalled. The invalidation deletes the
recorded fingerprint of the fixed names (or of the step) on the chosen units;
the next scheduled run of the step finds the fingerprint missing and
recomputes these units, with the reason ``fingerprint``, which the downstream
steps treat as a complete change of their input.

Only the fingerprint is deleted, not the entry: the history of the unit (last
computation, upstream watermark) is kept. The invalidation is persisted: if
the recomputing run fails, the units stay invalid and are taken up again by
the next run (unlike a one-off forcing by runtime parameters, lost with the
forced run). A fix that alters every unit is rather signalled by the
methodological lock, when it is committed; the invalidation remains the tool
of the recomputations **restricted to a scope**.

Never run it while the step runs: a pod that already loaded a fragment would
rewrite it with the old fingerprints, and the invalidation would be lost
silently. Run it between two runs (or under the same Argo mutex).

The registries are those of the Kedro catalog of the environment
(``state.<step>`` datasets, ``state.cursors`` for the DuckLake cursors of the
downstream steps), as the steps themselves read them. The project declares
the steps that may be invalidated (:class:`InvalidableStep`: dimensions of
their units, names of their fingerprints), the scope filters of its units and
the qualifiers of a name (``NAME/qualifier``), gathered in an
:class:`Invalidation` handed to :func:`armature.kedro.cli.make_cli`.
"""
# Importation des modules
from __future__ import annotations
# Modules de base
from dataclasses import dataclass
from typing import Any, Callable, Collection, FrozenSet, List, Mapping, Optional, Sequence, Tuple

# Modules du package
from armature.freshness import (
    ForceSpec,
    FreshnessRegistry,
    ScopeFilter,
    Unit,
    parse_force_list,
    split_qualified,
)

# Préfixe des datasets des registres de fraîcheur dans le catalogue (`state.<étape>`)
REGISTRY_DATASET_PREFIX = "state."
# Dataset du registre des curseurs DuckLake des étapes aval
CURSORS_DATASET = "state.cursors"
# Nombre maximal d'unités énumérées dans le compte rendu
MAX_LISTED_UNITS = 20
# Préfixe du compte rendu d'un aperçu
DRY_RUN_PREFIX = "[aperçu, rien n'est écrit] "

# Noms d'empreintes d'une étape, calculés depuis les paramètres de l'environnement
StepNames = Callable[[Mapping[str, Any]], Sequence[str]]
# Qualificatifs admis d'un nom, lus seulement si des noms sont demandés : le projet
# peut ainsi les tirer de sa méthodologie sans la charger à chaque commande `kedro`
Qualifiers = Callable[[], Collection[str]]


# Étape dont les empreintes peuvent être invalidées
@dataclass(frozen=True)
class InvalidableStep:
    """A step whose freshness registry may be invalidated.

    Attributes:
        name: Step name (``--step``), recorded in its registry.
        dimensions: Dimensions of its units; a scope filter applies to the
            step only when one of its dimensions is among them.
        names: Function giving, from the parameters of the environment, the
            names whose fingerprint the step records (read only when names
            are requested); ``None`` for a step recording a single
            fingerprint named after itself.
        dataset: Catalog dataset of its registry (``state.<name>`` when ``None``).

    Examples:
        >>> step = InvalidableStep("fit", frozenset({"edition"}))
        >>> step.registry_dataset, step.known_names({})
        ('state.fit', ('fit',))
    """

    name: str
    dimensions: FrozenSet[str]
    names: Optional[StepNames] = None
    dataset: Optional[str] = None

    @property
    def registry_dataset(self) -> str:
        """Catalog dataset of the registry of the step."""
        return self.dataset or f"{REGISTRY_DATASET_PREFIX}{self.name}"

    def known_names(self, parameters: Mapping[str, Any]) -> Tuple[str, ...]:
        """Return the names whose fingerprint the step records.

        Args:
            parameters: Merged parameters of the environment.

        Returns:
            The names, in registry order.
        """
        if self.names is None:
            return (self.name,)
        return tuple(str(name) for name in self.names(parameters))


# Déclarations d'invalidation d'un projet
@dataclass(frozen=True)
class Invalidation:
    """Declarations of a project for the invalidation of its fingerprints.

    Attributes:
        steps: Steps whose registry may be invalidated, in command order.
        scope_filters: Scope filters of the units (one option each:
            ``--<filter name>``), the very filters of a one-off forcing.
        qualifiers: Function giving the accepted qualifiers of a name
            (``NAME/qualifier``), called only when names are requested: a plain
            name invalidates every qualified fingerprint, a qualified one only
            its own. No qualifier is accepted by default.
        cursors_dataset: Catalog dataset of the DuckLake cursors of the
            downstream steps (``--reset-cursor``).

    Examples:
        >>> invalidation = Invalidation((InvalidableStep("fit", frozenset({"edition"})),))
        >>> invalidation.step_names
        ('fit',)
    """

    steps: Tuple[InvalidableStep, ...]
    scope_filters: Tuple[ScopeFilter, ...] = ()
    qualifiers: Qualifiers = tuple
    cursors_dataset: str = CURSORS_DATASET

    @property
    def step_names(self) -> Tuple[str, ...]:
        """Names of the steps, in command order."""
        return tuple(step.name for step in self.steps)

    def step(self, name: str) -> InvalidableStep:
        """Return a declared step.

        Args:
            name: Step name.

        Returns:
            The step.

        Raises:
            ValueError: If the step is not declared.
        """
        for step in self.steps:
            if step.name == name:
                return step
        raise ValueError(f"Unknown step '{name}', expected one of {list(self.step_names)}")

    # Validation des noms à invalider
    def resolve_names(
        self, step: str, names: Sequence[str], parameters: Mapping[str, Any]
    ) -> Optional[FrozenSet[str]]:
        """Validate the names to invalidate.

        A typo would otherwise silently invalidate nothing.

        Args:
            step: Step name.
            names: Requested names (empty: every fingerprint of the units).
            parameters: Merged parameters of the environment (read only when
                names are requested).

        Returns:
            The names, or ``None`` for every fingerprint.

        Raises:
            ValueError: If the step is unknown, or a name is not recorded by
                the step (or qualified by an unknown qualifier).

        Examples:
            >>> invalidation = Invalidation(
            ...     (InvalidableStep("fit", frozenset({"edition"}), lambda p: ("R2", "MAE")),),
            ...     qualifiers=lambda: ("train", "test"))
            >>> sorted(invalidation.resolve_names("fit", ["R2", "MAE/test"], {}))
            ['MAE/test', 'R2']
            >>> invalidation.resolve_names("fit", [], {}) is None
            True
        """
        declared = self.step(step)
        if not names:
            return None
        known = declared.known_names(parameters)
        qualifiers = frozenset(self.qualifiers())

        # Nom connu de l'étape, éventuellement qualifié par un qualificatif connu
        def _known(name: str) -> bool:
            base, qualifier = split_qualified(name)
            return base in known and (qualifier is None or qualifier in qualifiers)

        unknown = sorted(name for name in set(names) if not _known(name))
        if unknown:
            raise ValueError(f"Unknown name(s) {unknown} for step '{step}', expected among {list(known)}")
        return frozenset(names)

    # Construction du périmètre d'invalidation
    def build_scope(self, step: str, values: Mapping[str, Any]) -> Optional[ForceSpec]:
        """Build the unit filter of an invalidation.

        A filter on a dimension the units of the step do not have is rejected,
        rather than ignored as for a forcing: ignoring it would invalidate every
        unit of the step instead of the intended subset.

        Args:
            step: Step name.
            values: Values per filter name (``,`` or ``;`` separated strings).

        Returns:
            The filter, or ``None`` when no filter is given (every unit).

        Raises:
            ValueError: If the step is unknown, a filter is not declared, or a
                filter does not apply to the units of the step.

        Examples:
            >>> invalidation = Invalidation(
            ...     (InvalidableStep("fit", frozenset({"edition"})),),
            ...     scope_filters=(ScopeFilter("editions", ("edition",)),))
            >>> invalidation.build_scope("fit", {"editions": "E2017;E2022"}).scope_values("editions")
            ('E2017', 'E2022')
            >>> invalidation.build_scope("fit", {}) is None
            True
        """
        declared = self.step(step)
        filters = {scope_filter.name: scope_filter for scope_filter in self.scope_filters}
        unknown = sorted(set(values) - set(filters))
        if unknown:
            raise ValueError(f"Unknown scope filter(s) {unknown}, expected among {sorted(filters)}")
        parsed = {name: parse_force_list(values.get(name)) for name in filters}
        for name, given in parsed.items():
            if given and not (set(filters[name].dimensions) & set(declared.dimensions)):
                raise ValueError(
                    f"Filter '{name}' does not apply to step '{step}' "
                    f"(unit dimensions: {sorted(declared.dimensions)})"
                )
        if not any(parsed.values()):
            return None
        return ForceSpec.of(self.scope_filters, **parsed)


# Compte rendu d'une invalidation
@dataclass(frozen=True)
class InvalidationOutcome:
    """Outcome of an invalidation.

    Attributes:
        step: Step name.
        units: Units (or cursors) invalidated, or that would be in a dry run.
        dry_run: Whether nothing was written.
        cursors: Whether the DuckLake cursors were reset instead of fingerprints.

    Examples:
        >>> InvalidationOutcome("fit", (), dry_run=True).lines()
        ["[aperçu, rien n'est écrit] 0 unité(s) invalidée(s) pour l'étape 'fit' : aucune"]
    """

    step: str
    units: Tuple[Unit, ...]
    dry_run: bool = False
    cursors: bool = False

    def lines(self) -> List[str]:
        """Return the report lines, in French as the operating procedures.

        Returns:
            One line, plus the announcement of the recomputation when units
            were invalidated and written.
        """
        prefix = DRY_RUN_PREFIX if self.dry_run else ""
        if self.cursors:
            names = ", ".join(unit.get("schema") or "" for unit in self.units) or "aucun"
            return [f"{prefix}{len(self.units)} curseur(s) réinitialisé(s) pour l'étape '{self.step}' : {names}"]
        shown = ", ".join(unit.key for unit in self.units[:MAX_LISTED_UNITS])
        more = f" (+{len(self.units) - MAX_LISTED_UNITS})" if len(self.units) > MAX_LISTED_UNITS else ""
        summary = (
            f"{prefix}{len(self.units)} unité(s) invalidée(s) pour l'étape '{self.step}' : "
            f"{shown or 'aucune'}{more}"
        )
        lines = [summary]
        if self.units and not self.dry_run:
            lines.append(f"Elles seront recalculées à la prochaine exécution de l'étape '{self.step}'.")
        return lines


# Fonction d'invalidation des empreintes d'une étape
def invalidate_step(
    registry: FreshnessRegistry,
    names: Optional[Collection[str]],
    scope: Optional[ForceSpec],
    *,
    dry_run: bool = False,
) -> List[Unit]:
    """Invalidate the fingerprints of a step, then persist them (unless dry run).

    Args:
        registry: Freshness registry of the step.
        names: Names whose fingerprint is deleted (``None``: all).
        scope: Unit filter (``None``: every unit).
        dry_run: When true, nothing is written.

    Returns:
        The units invalidated (or that would be, in a dry run).
    """
    units = registry.invalidate(names, scope)
    if not dry_run:
        registry.save()
    return units


# Fonction de réinitialisation des curseurs d'une étape
def reset_cursors(registry: FreshnessRegistry, step: str, *, dry_run: bool = False) -> List[Unit]:
    """Invalidate the cursors of a step: its next run re-reads all its sources.

    Args:
        registry: Registry of the cursors.
        step: Step name.
        dry_run: When true, nothing is written.

    Returns:
        The cursors invalidated.
    """
    from armature.ducklake.cursors import StepCursors

    cursors = StepCursors(registry, step)
    units = cursors.invalidate()
    if not dry_run:
        cursors.save()
    return units


# Fonction d'invalidation complète (sans ligne de commande ni session Kedro)
def invalidate(
    invalidation: Invalidation,
    step: str,
    *,
    load: Callable[[str], FreshnessRegistry],
    parameters: Optional[Mapping[str, Any]] = None,
    names: Sequence[str] = (),
    scope: Optional[Mapping[str, Any]] = None,
    dry_run: bool = False,
    reset_cursor: bool = False,
) -> InvalidationOutcome:
    """Invalidate fingerprints (or reset cursors) of a step.

    Every argument is validated before any registry is read: an invalid name
    or filter writes nothing.

    Args:
        invalidation: Declarations of the project.
        step: Step name.
        load: Loader of a catalog dataset by name (``catalog.load``).
        parameters: Merged parameters of the environment (names of the steps).
        names: Names whose fingerprint is deleted (``,`` or ``;`` separated
            strings accepted); every fingerprint when empty.
        scope: Values per scope filter name.
        dry_run: When true, nothing is written.
        reset_cursor: Invalidate the DuckLake cursors of the step instead of
            fingerprints: its next run re-reads all its sources.

    Returns:
        The outcome.

    Raises:
        ValueError: If the step, a name or a filter is invalid.
    """
    declared = invalidation.step(step)
    if reset_cursor:
        units = reset_cursors(load(invalidation.cursors_dataset), declared.name, dry_run=dry_run)
        return InvalidationOutcome(declared.name, tuple(units), dry_run=dry_run, cursors=True)
    requested = [name for value in names for name in parse_force_list(value)]
    resolved = invalidation.resolve_names(declared.name, requested, parameters or {})
    unit_scope = invalidation.build_scope(declared.name, dict(scope or {}))
    units = invalidate_step(load(declared.registry_dataset), resolved, unit_scope, dry_run=dry_run)
    return InvalidationOutcome(declared.name, tuple(units), dry_run=dry_run)
