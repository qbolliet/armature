"""Decision of the units to (re)compute, and upstream marks.

A unit is recomputed when at least one of the following holds, the first
matching reason winning (``first`` > ``forced`` > ``pending`` > ``new_data`` >
``fingerprint``):

1. it was never computed (``first``);
2. it falls within the scope of a one-off forcing (``forced``);
3. an upstream change read from a cursor touched it (``pending``);
4. its upstream is more recent than its ``upstream_watermark`` (``new_data``);
5. the fingerprint of a requested metric or method differs from the recorded
   one, or is missing (``fingerprint``).
"""
# Importation des modules
from __future__ import annotations
# Modules de base
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Callable, Dict, FrozenSet, Iterable, Literal, Mapping, Optional, Sequence, Tuple

# Modules du package
from armature.freshness.fingerprint import format_instant, parse_instant, split_qualified
from armature.freshness.force import ForceSpec
from armature.freshness.registry import FreshnessRegistry, RegistryEntry, Unit

# Raisons de calcul d'une unité, de la plus prioritaire à la moins prioritaire
Reason = Literal["first", "forced", "pending", "new_data", "fingerprint"]
REASONS: Tuple[str, ...] = ("first", "forced", "pending", "new_data", "fingerprint")

# Champ libre d'une entrée portant le snapshot amont pris en compte (UpstreamMark)
UPSTREAM_SNAPSHOT_KEY = "upstream_snapshot"


# Classe de plan de calcul d'une unité
@dataclass(frozen=True)
class UnitPlan:
    """Why a unit is (re)computed, and which metrics or methods are concerned.

    Args:
        reason: One of ``first``, ``forced``, ``pending``, ``new_data``,
            ``fingerprint``.
        names: Metrics or methods to recompute (a subset of the requested
            ones). Wide-table steps (one column per metric) still recompute every
            metric of a planned unit; ``names`` matters to long tables.
    """

    reason: str
    names: FrozenSet[str]



# Signature du prédicat « amont nouveau » (surchargeable par étape)
NewDataPredicate = Callable[[Unit, RegistryEntry, Any], bool]


# Prédicat par défaut : amont plus récent que le watermark enregistré
def upstream_is_newer(unit: Unit, entry: RegistryEntry, watermark: Optional[datetime]) -> bool:
    """Default ``new_data`` rule: the upstream is more recent than the recorded watermark.

    Args:
        unit: The unit (unused by the default rule).
        entry: Its registry entry.
        watermark: Current upstream instant of the unit (``None``: unknown).

    Returns:
        ``True`` when ``watermark`` is strictly more recent than the entry's
        ``upstream_watermark`` (or the entry has none).
    """
    if watermark is None:
        return False
    return entry.upstream_watermark is None or watermark > entry.upstream_watermark


# Classe de marque amont issue du registre de téléchargement
@dataclass(frozen=True)
class UpstreamMark:
    """What the download registry says about the data a unit reads.

    Built from the ``last_modified`` / ``last_modified_snapshot`` fields of
    the registry entries covering the unit: unlike ``last_download``, they only
    move when the data actually changed.

    Args:
        modified: Most recent ``last_modified`` of the covering entries
            (``None`` when no data was ever written).
        snapshot: Most recent ``last_modified_snapshot`` (``None`` when no
            covering entry knows its snapshot: the download write did not
            report one).

    Examples:
        >>> mark = UpstreamMark.combine([
        ...     UpstreamMark.of_entry(parse_instant("2026-01-02"), 12),
        ...     UpstreamMark.of_entry(parse_instant("2026-01-01"), None),
        ... ])
        >>> mark.snapshot, mark.modified.day
        (12, 2)
    """

    modified: Optional[datetime] = None
    snapshot: Optional[int] = None

    # Marque d'une seule entrée de registre
    @classmethod
    def of_entry(cls, modified: Any, snapshot: Optional[int]) -> "UpstreamMark":
        """Build the mark of one registry entry.

        Args:
            modified: Its ``last_modified`` (datetime or ISO text).
            snapshot: Its ``last_modified_snapshot``.

        Returns:
            The mark.
        """
        return cls(
            modified=parse_instant(modified),
            snapshot=int(snapshot) if snapshot is not None else None,
        )

    # Combinaison des marques de plusieurs entrées (maximum champ par champ)
    @classmethod
    def combine(cls, marks: Iterable["UpstreamMark"]) -> "UpstreamMark":
        """Combine the marks of several registry entries covering one unit.

        Args:
            marks: Marks to combine.

        Returns:
            The field-wise maximum (``None`` ignored).
        """
        modified: Optional[datetime] = None
        snapshot: Optional[int] = None
        for mark in marks:
            modified = _max_optional(modified, mark.modified)
            snapshot = _max_optional(snapshot, mark.snapshot)
        return cls(modified, snapshot)

    # Absence de toute donnée écrite
    @property
    def is_empty(self) -> bool:
        """Whether no covering entry ever wrote data."""
        return self.modified is None and self.snapshot is None

    # Champs enregistrés dans une entrée calculée sur cette marque
    def recorded(self) -> Tuple[Optional[datetime], Dict[str, Any]]:
        """Return the ``upstream_watermark`` and the extra fields to record.

        Returns:
            ``(modified, {"upstream_snapshot": snapshot})``; the mapping is
            empty when the snapshot is unknown.

        Examples:
            >>> UpstreamMark(None, 5).recorded()
            (None, {'upstream_snapshot': 5})
        """
        extra = {UPSTREAM_SNAPSHOT_KEY: int(self.snapshot)} if self.snapshot is not None else {}
        return self.modified, extra

    # Représentation JSON (identifiant de passe d'une étape, journalisation)
    def to_json(self) -> Dict[str, Any]:
        """Serialise the mark (instants as ISO text)."""
        return {
            "modified": format_instant(self.modified),
            "snapshot": self.snapshot,
        }


# Fonction de maximum tolérant les valeurs absentes
def _max_optional(left: Any, right: Any) -> Any:
    """Return the maximum of two values, ``None`` being ignored."""
    if left is None:
        return right
    if right is None:
        return left
    return max(left, right)


# Prédicat « amont modifié » fondé sur les marques du registre de téléchargement
def upstream_mark_is_newer(unit: Unit, entry: RegistryEntry, mark: Any) -> bool:
    """``new_data`` rule on :class:`UpstreamMark` values.

    The data read by a unit changed since its computation when either:

    - the mark's snapshot is greater than the one recorded with the entry
      (``upstream_snapshot``): snapshots follow the commit order, so two
      overlapping queries committed in an order different from their capture
      order cannot hide each other;
    - the mark's ``modified`` instant is more recent than the entry's
      ``upstream_watermark``. This date comparison is the only one available
      when a download write reported no snapshot (``statflows`` records
      ``last_modified_snapshot=None`` then): without it, such a change would
      never be seen.

    Args:
        unit: The unit (unused).
        entry: Its registry entry.
        mark: Its current :class:`UpstreamMark` (``None``: unknown, never
            stale).

    Returns:
        Whether the data read by the unit changed since its computation.

    Examples:
        >>> t1, t2 = parse_instant("2026-01-01"), parse_instant("2026-01-02")
        >>> done = RegistryEntry(Unit.of(v="a"), t2, upstream_watermark=t1,
        ...                      extra={"upstream_snapshot": 7})
        >>> upstream_mark_is_newer(done.unit, done, UpstreamMark(t1, 7))
        False
        >>> upstream_mark_is_newer(done.unit, done, UpstreamMark(t1, 8))
        True
        >>> upstream_mark_is_newer(done.unit, done, UpstreamMark(t2, None))
        True
    """
    if mark is None or mark.is_empty:
        return False
    recorded = entry.extra.get(UPSTREAM_SNAPSHOT_KEY)
    if recorded is not None and mark.snapshot is not None and mark.snapshot > int(recorded):
        return True
    return mark.modified is not None and (
        entry.upstream_watermark is None or mark.modified > entry.upstream_watermark
    )


# Fonction de marquage des unités touchées par un changement amont
def mark_pending(
    registry: "FreshnessRegistry", units: Iterable[Unit], snapshot: Optional[int]
) -> int:
    """Flag units as pending (in memory until ``registry.save()``).

    First phase of the cursor protocol (:mod:`armature.ducklake.cursors`):
    the units touched by the changes just read are flagged and the registry
    saved **before** the cursor moves forward, so that a failed, interrupted
    or budget-limited run loses nothing. A unit never computed gets an entry
    without ``last_computed`` (planned ``first``).

    Args:
        registry: Freshness registry of the step.
        units: Units touched.
        snapshot: Snapshot the changes were read up to (recorded in
            ``pending_since``); ``-1`` is recorded when unknown.

    Returns:
        Number of units newly flagged (already pending units are left as is).

    Examples:
        >>> from armature.freshness.registry import _EmptyLoader
        >>> registry = FreshnessRegistry("{v}.json", None, "demo", lambda u: u.key,
        ...                              loader=_EmptyLoader())
        >>> mark_pending(registry, [Unit.of(v="a")], 12), registry.get(Unit.of(v="a")).pending_since
        (1, 12)
    """
    value = int(snapshot) if snapshot is not None else -1
    flagged = 0
    for unit in units:
        entry = registry.get(unit)
        if entry is not None and entry.pending_since is not None:
            continue
        if entry is None:
            entry = RegistryEntry(unit=unit, last_computed=None, reason="first")
        registry.upsert(replace(entry, pending_since=value))
        flagged += 1
    return flagged


# Fonction de décision des unités à (re)calculer
def units_to_compute(
    planned: Iterable[Unit],
    registry: FreshnessRegistry,
    upstream: Mapping[Unit, Any],
    requested: Mapping[str, str],
    force: ForceSpec,
    *,
    step: str,
    is_new_data: Optional[NewDataPredicate] = None,
) -> Dict[Unit, UnitPlan]:
    """Return, per stale unit, the reason and the metrics or methods to (re)compute.

    A unit gets a single plan, the first matching reason winning:

    - ``first``: absent from the registry, or a pass started and never
      completed (``last_computed`` is ``None``) → every requested name;
    - ``forced``: within the forcing scope → the forced names among
      ``requested``, or all of them;
    - ``pending``: an upstream change read from a cursor touched it
      (``pending_since`` set) → every requested name;
    - ``new_data``: ``is_new_data(unit, entry, upstream[unit])`` → every name;
    - ``fingerprint``: the names whose fingerprint differs from, or is missing
      in, the recorded ones → those names only.

    Args:
        planned: Candidate units (the units that exist upstream).
        registry: Freshness registry of the step.
        upstream: Current upstream mark per unit (missing → ``None``): an
            instant for the default rule, any value understood by
            ``is_new_data`` otherwise (e.g. an :class:`UpstreamMark`).
        requested: Current fingerprint per metric or method name.
        force: One-off forcing.
        step: Step name (matched against the forcing).
        is_new_data: Staleness rule; :func:`upstream_is_newer` by default.

    Returns:
        Mapping ``unit -> UnitPlan`` for the units to compute (empty when all
        are fresh).

    Examples:
        >>> from armature.freshness.registry import _EmptyLoader
        >>> registry = FreshnessRegistry("{edition}.json", None, "demo", lambda u: u.key,
        ...                              loader=_EmptyLoader())
        >>> unit = Unit.of(edition="E1")
        >>> units_to_compute([unit], registry, {}, {"m": "1"}, ForceSpec(), step="demo")[unit].reason
        'first'
    """
    rule = is_new_data or upstream_is_newer
    all_names = frozenset(requested)
    plans: Dict[Unit, UnitPlan] = {}
    for unit in planned:
        entry = registry.get(unit)
        if entry is None or entry.last_computed is None:
            plans[unit] = UnitPlan("first", all_names)
        elif force.covers(step, unit, requested):
            plans[unit] = UnitPlan("forced", force.names_for(requested))
        elif entry.pending_since is not None:
            plans[unit] = UnitPlan("pending", all_names)
        elif rule(unit, entry, upstream.get(unit)):
            plans[unit] = UnitPlan("new_data", all_names)
        else:
            changed = frozenset(
                name for name, value in requested.items() if entry.fingerprints.get(name) != value
            )
            if changed:
                plans[unit] = UnitPlan("fingerprint", changed)
    return plans


# Fonction de détermination des qualificatifs (sens) à recalculer
def qualifiers_to_compute(
    plans: Mapping[Unit, UnitPlan], order: Sequence[str]
) -> Tuple[str, ...]:
    """Return the qualifiers (directions of computation) named by a set of plans.

    A wide-table step keyed by qualified fingerprints (``mean/outbound``)
    recomputes, for its planned units, only the directions whose fingerprint
    is stale: adding a direction to the configuration then computes that
    direction alone. A plain name in a plan designates every qualifier.

    Args:
        plans: Plans of the units to compute.
        order: Every configured qualifier, in output order.

    Returns:
        The qualifiers of ``order`` named by at least one plan, in that order.

    Examples:
        >>> unit = Unit.of(edition="E1")
        >>> qualifiers_to_compute({unit: UnitPlan("fingerprint", frozenset({"max/outbound"}))},
        ...                       ("inbound", "outbound"))
        ('outbound',)
        >>> qualifiers_to_compute({unit: UnitPlan("first", frozenset({"total"}))}, ("inbound",))
        ('inbound',)
    """
    named = set()
    for plan in plans.values():
        for key in plan.names:
            qualifier = split_qualified(key)[1]
            if qualifier is None:
                return tuple(order)
            named.add(qualifier)
    return tuple(item for item in order if item in named)



# Fonction de construction des métriques de fraîcheur d'une exécution
def plan_metrics(plans: Mapping[Unit, UnitPlan], n_candidates: Optional[int] = None) -> Dict[str, float]:
    """Run metrics describing a freshness decision.

    Args:
        plans: Result of :func:`units_to_compute`.
        n_candidates: Number of candidate units examined, when known.

    Returns:
        ``freshness/units_planned`` and one ``freshness/units_<reason>`` per
        reason (zero included), plus ``freshness/units_candidates`` when
        ``n_candidates`` is given.

    Examples:
        >>> plan_metrics({Unit.of(v="a"): UnitPlan("forced", frozenset())})["freshness/units_forced"]
        1.0
    """
    counts = Counter(plan.reason for plan in plans.values())
    metrics = {"freshness/units_planned": float(len(plans))}
    metrics.update({f"freshness/units_{reason}": float(counts.get(reason, 0)) for reason in REASONS})
    if n_candidates is not None:
        metrics["freshness/units_candidates"] = float(n_candidates)
    return metrics
