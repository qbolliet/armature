"""Instants, methodological fingerprints and qualified fingerprint keys.

A fingerprint digests the name of a metric, method or step together with the
parameters that shape its values: a fingerprint that differs from the recorded
one makes the unit stale. Instants are always handled as UTC-aware datetimes.
"""
# Importation des modules
from __future__ import annotations
# Modules de base
from datetime import datetime, timezone
import hashlib
import json
import logging
from typing import Any, Collection, Mapping, Optional, Tuple

# Initialisation du logger
logger = logging.getLogger(__name__)


# Fonction de lecture d'un instant ISO-8601 en datetime UTC
def parse_instant(value: Any) -> Optional[datetime]:
    """Parse an ISO-8601 instant (or a datetime) into a UTC-aware datetime.

    Args:
        value: ISO-8601 string (``Z`` suffix accepted), ``datetime`` or ``None``.

    Returns:
        UTC-aware datetime, or ``None`` when the value is empty or unparsable.
        Naive values are interpreted as UTC.

    Examples:
        >>> parse_instant("2026-09-16T03:12:44Z").isoformat()
        '2026-09-16T03:12:44+00:00'
        >>> parse_instant(None) is None, parse_instant("not a date") is None
        (True, True)
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            logger.warning("Instant de registre illisible ignoré : %r", value)
            return None
    # Normalisation en UTC (un instant naïf est réputé UTC)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


# Fonction de sérialisation d'un instant
def format_instant(value: Optional[datetime]) -> Optional[str]:
    """Serialise an instant as ISO-8601 UTC text (``None`` kept).

    Args:
        value: Instant to serialise.

    Returns:
        ISO-8601 text, or ``None``.

    Examples:
        >>> format_instant(datetime(2026, 1, 2, tzinfo=timezone.utc))
        '2026-01-02T00:00:00+00:00'
    """
    parsed = parse_instant(value)
    return parsed.isoformat() if parsed is not None else None


# Fonction de capture de l'instant courant
def utc_now() -> datetime:
    """Return the current UTC instant (seconds precision).

    Returns:
        UTC-aware datetime.
    """
    return datetime.now(timezone.utc).replace(microsecond=0)


# Fonction de calcul de l'empreinte méthodologique
def fingerprint(name: str, params: Mapping[str, Any]) -> str:
    """Stable 16-hex digest of a metric, method or step methodology.

    The payload is serialised as canonical JSON (sorted keys, no blanks,
    ``str`` fallback for non-JSON values), hence stable across runs, platforms
    and key orders. The code of a metric is deliberately not digested (a
    comment change would recompute everything): a formula fix is propagated by
    invalidating the recorded fingerprints (:meth:`FreshnessRegistry.invalidate`).

    Args:
        name: Name of the metric, method or step.
        params: Parameters influencing its written values.

    Returns:
        The first 16 hexadecimal characters of the SHA-256 digest.

    Examples:
        >>> fingerprint("mean", {"window": 12})
        '253466e0b250879e'
        >>> fingerprint("mean", {"b": 1, "a": 2}) == fingerprint("mean", {"a": 2, "b": 1})
        True
        >>> fingerprint("mean", {"window": 6}) != fingerprint("mean", {"window": 12})
        True
    """
    payload = json.dumps(
        {"name": name, "params": params},
        sort_keys=True,
        default=str,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


# Séparateur entre un nom de métrique et son qualificatif (une variante de calcul, un sens)
QUALIFIER_SEPARATOR = "/"


# Fonction de construction d'une clé d'empreinte qualifiée
def qualified_name(name: str, qualifier: str) -> str:
    """Qualify a metric name, e.g. by a direction of computation.

    Two instances of a metric computed in two directions share a name: their
    fingerprints are kept under qualified keys, so that adding a direction only
    makes that direction stale.

    Args:
        name: Metric name.
        qualifier: Qualifier (a direction of computation).

    Returns:
        ``"<name>/<qualifier>"``.

    Examples:
        >>> qualified_name("mean", "outbound")
        'mean/outbound'
    """
    return f"{name}{QUALIFIER_SEPARATOR}{qualifier}"


# Fonction de décomposition d'une clé d'empreinte qualifiée
def split_qualified(key: str) -> Tuple[str, Optional[str]]:
    """Split a fingerprint key into its name and qualifier.

    Args:
        key: A plain (``"mean"``) or qualified (``"mean/outbound"``) key.

    Returns:
        ``(name, qualifier)``, the qualifier being ``None`` for a plain key.

    Examples:
        >>> split_qualified("mean/outbound"), split_qualified("total")
        (('mean', 'outbound'), ('total', None))
    """
    name, separator, qualifier = key.partition(QUALIFIER_SEPARATOR)
    return (name, qualifier) if separator else (key, None)


# Fonction de correspondance entre une clé d'empreinte et des noms demandés
def name_matches(key: str, names: Collection[str]) -> bool:
    """Tell whether a fingerprint key is designated by a set of names.

    A plain name designates every qualified key of that name (``mean`` matches
    ``mean/inbound`` and ``mean/outbound``), a qualified name only itself — so that
    forcing or invalidating a metric covers every direction unless one is
    named.

    Args:
        key: Fingerprint key.
        names: Requested names, plain or qualified.

    Returns:
        ``True`` when ``key`` or its unqualified name is in ``names``.

    Examples:
        >>> name_matches("mean/outbound", {"mean"}), name_matches("mean/outbound", {"mean/inbound"})
        (True, False)
    """
    return key in names or split_qualified(key)[0] in names
