"""One-off forcing of a recomputation, read from the run-time parameters.

A forcing names the steps, metrics or methods to recompute whatever their
freshness, possibly restricted to a scope of units. The scope filters are
declared by the project (:class:`ScopeFilter`): the unit dimensions each one
applies to, and how its values match. This module only holds the mechanism.

Forcing values are comma- **or** semicolon-separated strings. ``kedro run
--params`` splits its argument on commas *before* separating keys from values,
so a value holding a comma (``PERIODS=2020,2021``) fails there; use the
semicolon on that command line (``PERIODS=2020;2021``). Both separators are
accepted everywhere else (YAML, Argo parameters, environment variables).
"""
# Importation des modules
from __future__ import annotations
# Modules de base
from dataclasses import dataclass
import os
import re
from typing import Any, Collection, FrozenSet, List, Mapping, Optional, Sequence, Tuple

# Modules du package
from armature.freshness.fingerprint import name_matches
from armature.freshness.registry import Unit

# Valeur de FORCE_STEPS forçant toutes les étapes
FORCE_ALL = "all"

# Séparateurs acceptés dans les valeurs de forçage (« ; » requis sous kedro run --params)
_FORCE_SEPARATORS = re.compile(r"[,;]")

# Variables d'environnement de forçage, par champ de ForceSpec (hors filtres de
# périmètre, dont la variable découle du nom déclaré par le projet)
FORCE_ENV_VARIABLES: Mapping[str, str] = {
    "steps": "FORCE_STEPS",
    "metrics": "FORCE_METRICS",
    "methods": "FORCE_METHODS",
}


# Fonction de lecture d'une valeur de forçage en liste de chaînes
def parse_force_list(value: Any) -> Tuple[str, ...]:
    """Parse a forcing value into a tuple of non-empty strings.

    Accepts a string separated by commas or semicolons (the semicolon is the
    one that survives ``kedro run --params``, which splits its argument on
    commas), a YAML list, a number (``OmegaConf`` turns ``2020`` into an
    integer) or ``None``.

    Args:
        value: Raw value from the run-time parameters or the environment.

    Returns:
        Distinct values, in order of appearance.

    Examples:
        >>> parse_force_list("north, south"), parse_force_list("2020;2021")
        (('north', 'south'), ('2020', '2021'))
        >>> parse_force_list(["28", 8541]), parse_force_list(2020), parse_force_list("")
        (('28', '8541'), ('2020',), ())
    """
    if value is None:
        return ()
    if isinstance(value, bool):
        return (str(value).lower(),)
    if isinstance(value, (int, float)):
        return (str(int(value)) if float(value).is_integer() else str(value),)
    if isinstance(value, (list, tuple, set, frozenset)):
        items: List[str] = []
        for item in value:
            items.extend(parse_force_list(item))
        return tuple(dict.fromkeys(items))
    parts = (part.strip() for part in _FORCE_SEPARATORS.split(str(value)))
    return tuple(dict.fromkeys(part for part in parts if part))


# Classe de filtre de périmètre de forçage, déclarée par le projet
@dataclass(frozen=True)
class ScopeFilter:
    """Scope filter of a forcing, declared by the project.

    The project declares which unit dimensions a filter applies to and how its
    values match; the forcing only applies the declarations it is given.

    Args:
        name: Lower-case filter name (``"regions"``): keyword of
            :meth:`ForceSpec.of` and field of :meth:`ForceSpec.describe`. Its
            upper-case form is the key under ``FORCE_SCOPE`` in the run-time
            parameters (``REGIONS``) and, prefixed by ``FORCE_``, the
            environment variable that overrides it (``FORCE_REGIONS``).
        dimensions: Unit dimensions the filter applies to. A unit having none
            of them passes the filter: a filter on periods is ignored by a unit
            computed on all its periods at once.
        by_prefix: Whether a value matches by prefix (hierarchical codes:
            ``"85"`` covers ``"8541"``) rather than exactly.

    Raises:
        ValueError: If ``name`` is empty or one of the step, metric and method
            fields of the forcing.

    Examples:
        >>> items = ScopeFilter("items", ("item",), by_prefix=True)
        >>> items.parameter, items.variable
        ('ITEMS', 'FORCE_ITEMS')
        >>> items.matches("8541", ("85",)), items.matches("8541", ("84",))
        (True, False)
        >>> ScopeFilter("regions", ("region",)).matches("north", ("north",))
        True
    """

    name: str
    dimensions: Tuple[str, ...]
    by_prefix: bool = False

    # Vérification des arguments
    def __post_init__(self) -> None:
        if not self.name or self.name in FORCE_ENV_VARIABLES:
            raise ValueError(
                f"Invalid scope filter name {self.name!r}: it must be non-empty and differ "
                f"from {sorted(FORCE_ENV_VARIABLES)}"
            )

    # Clé du filtre sous FORCE_SCOPE dans les paramètres d'exécution
    @property
    def parameter(self) -> str:
        """Key of the filter under ``FORCE_SCOPE`` (upper-case name)."""
        return self.name.upper()

    # Variable d'environnement surchargeant le filtre
    @property
    def variable(self) -> str:
        """Environment variable overriding the filter (``FORCE_<NAME>``)."""
        return f"FORCE_{self.name.upper()}"

    # Correspondance d'une valeur de dimension aux valeurs acceptées
    def matches(self, value: str, accepted: Collection[str]) -> bool:
        """Tell whether a dimension value is accepted by the filter.

        Args:
            value: Value of one of the filtered dimensions of a unit.
            accepted: Values selected by the forcing.

        Returns:
            ``True`` when ``value`` starts with one of ``accepted``
            (``by_prefix``), or equals one of them otherwise.
        """
        if self.by_prefix:
            return any(value.startswith(prefix) for prefix in accepted)
        return value in accepted


# Classe de spécification d'un forçage
@dataclass(frozen=True)
class ForceSpec:
    """One-off forcing of a recomputation, from the run-time parameters.

    A step is forced when it is listed in ``steps`` (or ``steps`` holds
    ``all``), **or** when ``metrics`` / ``methods`` name one of the metrics or
    methods it computes — so ``FORCE_METRICS=<metric>`` alone recomputes that
    metric everywhere. The fingerprints recorded after a forced pass are the
    current ones: the next run therefore recomputes nothing. Forcing is
    ephemeral (a failed forced run must be submitted again); to recompute after
    a formula fix, prefer :meth:`~armature.freshness.FreshnessRegistry.invalidate`,
    which is persisted.

    The scope filters restrict the forced units of a step; a filter on a
    dimension the unit does not have is ignored (see :class:`ScopeFilter`).

    Args:
        steps: Forced step names, or ``all``.
        metrics: Forced metric names.
        methods: Forced method names.
        scope: Pairs ``(filter, accepted values)`` of the non-empty scope
            filters, in declaration order; built by :meth:`of` or
            :meth:`from_runtime`.

    Examples:
        >>> regions = (ScopeFilter("regions", ("region",)),)
        >>> spec = ForceSpec.of(regions, steps=frozenset({"scores"}), regions=("north",))
        >>> spec.covers("scores", Unit.of(edition="E2", region="north", item="28"))
        True
        >>> spec.covers("scores", Unit.of(edition="E2", region="south", item="28"))
        False
        >>> ForceSpec(metrics=("mean",)).forces_step("scores", {"mean": "x", "max": "y"})
        True
    """

    steps: FrozenSet[str] = frozenset()
    metrics: Tuple[str, ...] = ()
    methods: Tuple[str, ...] = ()
    scope: Tuple[Tuple[ScopeFilter, Tuple[str, ...]], ...] = ()

    # Construction à partir des valeurs nommées des filtres déclarés
    @classmethod
    def of(
        cls,
        scope_filters: Sequence[ScopeFilter],
        *,
        steps: Collection[str] = frozenset(),
        metrics: Sequence[str] = (),
        methods: Sequence[str] = (),
        **values: Sequence[str],
    ) -> "ForceSpec":
        """Build a forcing, the scope given by filter name.

        Args:
            scope_filters: Scope filters declared by the project.
            steps: Forced step names, or ``all``.
            metrics: Forced metric names.
            methods: Forced method names.
            **values: Accepted values per filter name (a tuple of strings);
                empty or absent filters select every unit.

        Returns:
            The forcing specification.

        Raises:
            ValueError: If a name of ``values`` is not a declared filter.
            TypeError: If a value is a single string instead of a sequence.

        Examples:
            >>> filters = (ScopeFilter("regions", ("region",)), ScopeFilter("items", ("item",)))
            >>> ForceSpec.of(filters, steps={"scores"}, items=("12",)).scope_values("items")
            ('12',)
            >>> ForceSpec.of(filters, regions=()) == ForceSpec()
            True
        """
        declared = {scope_filter.name for scope_filter in scope_filters}
        unknown = sorted(set(values) - declared)
        if unknown:
            raise ValueError(f"Unknown scope filter(s) {unknown}: declared {sorted(declared)}")
        for name, accepted in values.items():
            if isinstance(accepted, str):
                raise TypeError(f"Scope filter '{name}' takes a sequence of values, not a string")
        # Filtres non vides seulement, dans l'ordre déclaré : deux forçages
        # équivalents sont égaux, quelle que soit leur construction
        scope = tuple(
            (scope_filter, tuple(values[scope_filter.name]))
            for scope_filter in scope_filters
            if values.get(scope_filter.name)
        )
        return cls(steps=frozenset(steps), metrics=tuple(metrics), methods=tuple(methods), scope=scope)

    # Construction depuis les paramètres d'exécution et l'environnement
    @classmethod
    def from_runtime(
        cls,
        runtime_params: Optional[Mapping[str, Any]],
        environ: Optional[Mapping[str, str]] = None,
        *,
        scope_filters: Sequence[ScopeFilter],
    ) -> "ForceSpec":
        """Build the forcing from the ``runtime`` parameters and the environment.

        Reads ``FORCE_STEPS``, ``FORCE_METRICS``, ``FORCE_METHODS`` and, for
        each declared filter, ``FORCE_SCOPE.<NAME>``; a non-empty environment
        variable (``FORCE_STEPS``, ``FORCE_METRICS``, ``FORCE_METHODS``,
        ``FORCE_<NAME>`` of a filter) overrides the parameter.

        Args:
            runtime_params: The ``runtime`` mapping, or the whole runtime file
                (``{"runtime": {...}}``); ``None`` for no parameter.
            environ: Environment (``os.environ`` by default).
            scope_filters: Scope filters declared by the project.

        Returns:
            The forcing specification (empty when nothing is set).

        Examples:
            >>> filters = (ScopeFilter("periods", ("period",)), ScopeFilter("editions", ("edition",)))
            >>> spec = ForceSpec.from_runtime(
            ...     {"runtime": {"FORCE_STEPS": "ingest", "FORCE_SCOPE": {"EDITIONS": "E1"}}},
            ...     environ={"FORCE_PERIODS": "2020;2021"},
            ...     scope_filters=filters,
            ... )
            >>> sorted(spec.steps), spec.scope_values("editions"), spec.scope_values("periods")
            (['ingest'], ('E1',), ('2020', '2021'))
        """
        params: Mapping[str, Any] = runtime_params or {}
        if isinstance(params.get("runtime"), Mapping):
            params = params["runtime"]
        scope = params.get("FORCE_SCOPE") or {}
        environ = os.environ if environ is None else environ
        raw = {
            "steps": params.get("FORCE_STEPS"),
            "metrics": params.get("FORCE_METRICS"),
            "methods": params.get("FORCE_METHODS"),
        }
        variables = dict(FORCE_ENV_VARIABLES)
        for scope_filter in scope_filters:
            raw[scope_filter.name] = scope.get(scope_filter.parameter)
            variables[scope_filter.name] = scope_filter.variable
        # Surcharge par l'environnement (valeurs non vides seulement)
        for name, variable in variables.items():
            value = environ.get(variable)
            if value is not None and value.strip():
                raw[name] = value
        values = {name: parse_force_list(value) for name, value in raw.items()}
        return cls.of(
            scope_filters,
            steps=frozenset(step.lower() for step in values.pop("steps")),
            metrics=values.pop("metrics"),
            methods=values.pop("methods"),
            **values,
        )

    # Absence de tout forçage
    @property
    def is_empty(self) -> bool:
        """Whether no step and no metric or method is forced."""
        return not (self.steps or self.metrics or self.methods)

    # Noms forcés (métriques et méthodes)
    @property
    def names(self) -> FrozenSet[str]:
        """Forced metric and method names."""
        return frozenset(self.metrics) | frozenset(self.methods)

    # Valeurs acceptées d'un filtre de périmètre
    def scope_values(self, name: str) -> Tuple[str, ...]:
        """Return the values accepted by a scope filter.

        Args:
            name: Filter name.

        Returns:
            The accepted values, empty when the filter selects every unit.
        """
        for scope_filter, accepted in self.scope:
            if scope_filter.name == name:
                return accepted
        return ()

    # Forçage d'une étape
    def forces_step(self, step: str, requested: Collection[str] = ()) -> bool:
        """Tell whether a step is forced.

        Args:
            step: Step name.
            requested: Metrics or methods the step computes.

        Returns:
            ``True`` when the step is listed (or ``all``), or when a forced
            metric or method is one of ``requested``.
        """
        if FORCE_ALL in self.steps or step.lower() in self.steps:
            return True
        return any(name_matches(key, self.names) for key in requested)

    # Appartenance d'une unité au périmètre de forçage
    def in_scope(self, unit: Unit) -> bool:
        """Tell whether a unit passes the scope filters.

        Args:
            unit: The unit.

        Returns:
            ``True`` when every filter on a dimension of the unit matches.
        """
        for scope_filter, accepted in self.scope:
            if not accepted:
                continue
            for dimension in scope_filter.dimensions:
                value = unit.get(dimension)
                if value is None:
                    continue
                if not scope_filter.matches(value, accepted):
                    return False
        return True

    # Couverture d'une unité d'une étape par le forçage
    def covers(self, step: str, unit: Unit, requested: Collection[str] = ()) -> bool:
        """Tell whether a unit of a step is forced.

        Args:
            step: Step name.
            unit: The unit.
            requested: Metrics or methods the step computes.

        Returns:
            ``True`` when the step is forced and the unit is in scope.
        """
        return self.forces_step(step, requested) and self.in_scope(unit)

    # Noms à recalculer pour une unité forcée
    def names_for(self, requested: Collection[str]) -> FrozenSet[str]:
        """Return the metrics or methods to recompute on a forced unit.

        Args:
            requested: Metrics or methods the step computes.

        Returns:
            The forced names among ``requested`` (a plain name selecting every
            qualified key of that name, see
            :func:`~armature.freshness.name_matches`), or all of ``requested``
            when none is named.

        Examples:
            >>> sorted(ForceSpec(metrics=("mean",)).names_for({"mean/inbound", "mean/outbound", "max/inbound"}))
            ['mean/inbound', 'mean/outbound']
        """
        chosen = {key for key in requested if name_matches(key, self.names)}
        return frozenset(chosen) if chosen else frozenset(requested)

    # Description du forçage (tag MLflow « forced »)
    def describe(self) -> str:
        """Describe the forcing for the ``forced`` run tag.

        Returns:
            ``field=values`` items joined by ``;`` (non-empty fields only):
            steps, metrics, methods, then the scope filters in declaration
            order.

        Examples:
            >>> ForceSpec(steps=frozenset({"scores"}), metrics=("mean",)).describe()
            'steps=scores;metrics=mean'
        """
        items: List[Tuple[str, List[str]]] = [
            ("steps", sorted(self.steps)),
            ("metrics", list(self.metrics)),
            ("methods", list(self.methods)),
        ]
        items.extend((scope_filter.name, list(accepted)) for scope_filter, accepted in self.scope)
        return ";".join(f"{name}={','.join(values)}" for name, values in items if values)
