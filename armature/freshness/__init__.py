"""Generic freshness registries: fragments, methodological fingerprints, forcing.

Every downstream step of a pipeline decides what to (re)compute from a
**freshness registry** indexed by *unit of work* (an edition, a region x item
pair, a context of a synthesis…). Each registry entry records:

- ``last_computed``: UTC instant captured *before* the computation started, so
  that an upstream update landing during the run is never missed;
- ``upstream_watermark``: the upstream instant the computation took into
  account;
- ``fingerprints``: one digest per metric or method, built from its name and
  the parameters that shape its values;
- ``reason``: why the unit was last computed (``first``, ``forced``,
  ``pending``, ``new_data`` or ``fingerprint``), which the downstream steps
  read to cascade a methodological change;
- ``pending_since``: set when an upstream change touching the unit was read
  from a DuckLake cursor (:mod:`armature.ducklake.cursors`) but the unit was
  not recomputed yet; the next successful computation clears it;
- free counters (``n_rows``…) and step-specific fields.

A unit is recomputed when at least one of the following holds, the first
matching reason winning (``first`` > ``forced`` > ``pending`` > ``new_data`` >
``fingerprint``):

1. it was never computed (``first``);
2. it falls within the scope of a one-off forcing (``forced``), given by the
   run-time parameters or the ``FORCE_*`` environment variables;
3. an upstream change read from a cursor touched it (``pending``);
4. its upstream is more recent than its ``upstream_watermark`` (``new_data``);
5. the fingerprint of a requested metric or method differs from the recorded
   one, or is missing (``fingerprint``): the metric was added, or its
   parameters changed, or its recorded fingerprint was **invalidated**.

Invalidation is the way to recompute after fixing a formula: the code carries
no version number, so a fix is not visible in the fingerprints.
:meth:`FreshnessRegistry.invalidate` (also exposed as a command) deletes the
recorded fingerprint of the fixed metrics (or of the step) on the chosen units;
the next scheduled run finds it missing and recomputes them, with the reason
``fingerprint``, which the downstream steps treat as a complete change of their
input. Unlike a forcing, an invalidation is persisted: a failed run leaves the
units invalid and the next run retries them.

Registries are split into **fragments**, one JSON file per partition of the
units, so that a run never rewrites a huge file and two pods working on
disjoint partitions never overwrite each other's entries. Fragments are read
lazily, and only the fragments actually modified are written back.

The scope filters of a forcing are declared by the project
(:class:`ScopeFilter`): this package never names a dimension of a unit.
"""
# Importation des éléments d'intérêt du sous-module
# Instants, empreintes et clés qualifiées
from .fingerprint import (
    QUALIFIER_SEPARATOR,
    fingerprint,
    format_instant,
    name_matches,
    parse_instant,
    qualified_name,
    split_qualified,
    utc_now,
)
# Unités, entrées et registre fragmenté
from .registry import (
    SCHEMA_VERSION,
    FreshnessRegistry,
    RegistryEntry,
    Unit,
)
# Forçage ponctuel
from .force import (
    FORCE_ALL,
    FORCE_ENV_VARIABLES,
    ForceSpec,
    ScopeFilter,
    parse_force_list,
)
# Décision et marques amont
from .decision import (
    REASONS,
    UPSTREAM_SNAPSHOT_KEY,
    NewDataPredicate,
    Reason,
    UnitPlan,
    UpstreamMark,
    mark_pending,
    plan_metrics,
    qualifiers_to_compute,
    units_to_compute,
    upstream_is_newer,
    upstream_mark_is_newer,
)

# Réexport des éléments d'intérêt du sous-module
__all__ = [
    # Instants, empreintes et clés qualifiées
    "QUALIFIER_SEPARATOR",
    "fingerprint",
    "format_instant",
    "name_matches",
    "parse_instant",
    "qualified_name",
    "split_qualified",
    "utc_now",
    # Unités, entrées et registre fragmenté
    "SCHEMA_VERSION",
    "FreshnessRegistry",
    "RegistryEntry",
    "Unit",
    # Forçage ponctuel
    "FORCE_ALL",
    "FORCE_ENV_VARIABLES",
    "ForceSpec",
    "ScopeFilter",
    "parse_force_list",
    # Décision et marques amont
    "REASONS",
    "UPSTREAM_SNAPSHOT_KEY",
    "NewDataPredicate",
    "Reason",
    "UnitPlan",
    "UpstreamMark",
    "mark_pending",
    "plan_metrics",
    "qualifiers_to_compute",
    "units_to_compute",
    "upstream_is_newer",
    "upstream_mark_is_newer",
]
