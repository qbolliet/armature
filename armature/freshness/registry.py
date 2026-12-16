"""Freshness registries split into JSON fragments, and their units and entries.

A registry records, per unit of work, the state of its last computation
(:class:`RegistryEntry`). It is split into **fragments**, one JSON file per
partition of the units, so that a run never rewrites a huge file and two pods
working on disjoint partitions never overwrite each other's entries. Fragments
are read lazily, and only the fragments actually modified are written back.
"""
# Importation des modules
from __future__ import annotations
# Modules de base
from dataclasses import dataclass, field, replace
from datetime import datetime
import logging
from pathlib import Path
import re
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Collection,
    Dict,
    Iterator,
    List,
    Mapping,
    Optional,
    Set,
    Tuple,
)

# Modules du package
from armature.freshness.fingerprint import format_instant, name_matches, parse_instant
from armature.freshness.storage import JsonLoader, JsonSaver, sanitize_shard

# Import réservé au typage : le forçage dépend lui-même des unités de ce module
if TYPE_CHECKING:
    from armature.freshness.force import ForceSpec

# Initialisation du logger
logger = logging.getLogger(__name__)

# Version du format des fragments écrits par ce module
SCHEMA_VERSION = 2

# Clés réservées d'une entrée de fragment (le reste est rangé dans ``extra``)
_ENTRY_KEYS = frozenset(
    {
        "unit", "last_computed", "upstream_watermark", "fingerprints", "reason", "pending_since",
    }
)


# Classe d'unité de fraîcheur
@dataclass(frozen=True, order=True)
class Unit:
    """Hashable unit of freshness: an ordered tuple of named dimensions.

    Args:
        dims: ``(name, value)`` pairs, in declaration order, values as text.

    Examples:
        >>> unit = Unit.of(edition="E2", region="north", item="280530")
        >>> unit.key, unit.get("region")
        ('E2|north|280530', 'north')
        >>> unit == Unit.from_mapping(unit.as_dict())
        True
        >>> Unit.of(scope="global").key
        'global'
    """

    dims: Tuple[Tuple[str, str], ...]

    # Construction à partir d'arguments nommés
    @classmethod
    def of(cls, **dims: Any) -> "Unit":
        """Build a unit from keyword dimensions (values converted to text).

        Args:
            **dims: Dimensions of the unit, in order.

        Returns:
            The unit.

        Raises:
            ValueError: If no dimension is given.
        """
        return cls.from_mapping(dims)

    # Construction à partir d'un mapping (relecture JSON)
    @classmethod
    def from_mapping(cls, mapping: Mapping[str, Any]) -> "Unit":
        """Build a unit from a mapping (order of the mapping kept).

        Args:
            mapping: Dimension name -> value.

        Returns:
            The unit.

        Raises:
            ValueError: If the mapping is empty.
        """
        # Vérification des arguments
        if not mapping:
            raise ValueError("A unit needs at least one dimension")
        return cls(tuple((str(name), str(value)) for name, value in mapping.items()))

    # Valeur d'une dimension
    def get(self, name: str, default: Optional[str] = None) -> Optional[str]:
        """Return the value of a dimension, or ``default`` when absent.

        Args:
            name: Dimension name.
            default: Value returned when the unit has no such dimension.

        Returns:
            The dimension value.
        """
        for dim, value in self.dims:
            if dim == name:
                return value
        return default

    # Dimensions sous forme de dictionnaire
    def as_dict(self) -> Dict[str, str]:
        """Return the dimensions as an ordered dictionary."""
        return dict(self.dims)

    # Clé textuelle de l'unité dans un fragment
    @property
    def key(self) -> str:
        """Text key of the unit within a fragment (values joined by ``|``)."""
        return "|".join(value for _, value in self.dims)

    # Représentation textuelle
    def __str__(self) -> str:
        return self.key



# Classe d'entrée de registre
@dataclass
class RegistryEntry:
    """State of one unit in a freshness registry.

    Args:
        unit: The unit.
        last_computed: Instant captured before the last computation started
            (``None`` for a pass started but never completed).
        upstream_watermark: Upstream instant taken into account.
        fingerprints: Metric or method name -> fingerprint at computation time.
        reason: Reason of the last computation.
        extra: Step-specific fields (counters, ``fit_id``, ``years_scope``,
            ``years_written``, ``upstream_reasons``…), stored at the top level
            of the JSON entry.
        pending_since: Snapshot of the upstream change, read from a cursor,
            that made the unit stale while it is not recomputed yet; ``None``
            when nothing is pending. A new entry recorded after a successful
            computation clears it.

    Examples:
        >>> entry = RegistryEntry(Unit.of(edition="E1"), parse_instant("2026-01-01"),
        ...                       fingerprints={"ingest": "abc"}, reason="first",
        ...                       extra={"n_rows": 3})
        >>> RegistryEntry.from_json(entry.to_json()) == entry
        True
    """

    unit: Unit
    last_computed: Optional[datetime] = None
    upstream_watermark: Optional[datetime] = None
    fingerprints: Dict[str, str] = field(default_factory=dict)
    reason: str = "first"
    extra: Dict[str, Any] = field(default_factory=dict)
    pending_since: Optional[int] = None

    # Sérialisation JSON (format d'un fragment)
    def to_json(self) -> Dict[str, Any]:
        """Serialise the entry into its fragment representation.

        Returns:
            JSON-ready mapping; ``extra`` fields are stored at the top level.
        """
        payload: Dict[str, Any] = {
            "unit": self.unit.as_dict(),
            "last_computed": format_instant(self.last_computed),
            "upstream_watermark": format_instant(self.upstream_watermark),
            "fingerprints": dict(sorted(self.fingerprints.items())),
            "reason": self.reason,
        }
        for key, value in self.extra.items():
            if key not in _ENTRY_KEYS:
                payload[key] = value
        if self.pending_since is not None:
            payload["pending_since"] = int(self.pending_since)
        return payload

    # Désérialisation JSON
    @classmethod
    def from_json(cls, payload: Mapping[str, Any]) -> "RegistryEntry":
        """Read an entry from its fragment representation.

        Args:
            payload: Mapping produced by :meth:`to_json`.

        Returns:
            The entry.

        Raises:
            KeyError: If the payload has no ``unit``.
        """
        return cls(
            unit=Unit.from_mapping(payload["unit"]),
            last_computed=parse_instant(payload.get("last_computed")),
            upstream_watermark=parse_instant(payload.get("upstream_watermark")),
            fingerprints={str(k): str(v) for k, v in (payload.get("fingerprints") or {}).items()},
            reason=str(payload.get("reason") or "first"),
            extra={k: v for k, v in payload.items() if k not in _ENTRY_KEYS},
            pending_since=(
                int(payload["pending_since"]) if payload.get("pending_since") is not None else None
            ),
        )



# Fonction de conversion d'un chemin en texte POSIX
def _posix(path: Any) -> str:
    """Return a path as POSIX text (registry paths double as S3 keys)."""
    return str(path).replace("\\", "/")


# Classe de registre de fraîcheur fragmenté
class FreshnessRegistry:
    """Freshness registry of one step, split into JSON fragments.

    The fragment of a unit lives at ``path_template`` formatted with the
    unit's dimensions (each value sanitised into a safe file name), e.g.
    ``"project/state/scores/{edition}/{region}.json"``.
    A template without any field is a single-fragment registry.

    Fragments are loaded lazily, on the first access to one of their units,
    and :meth:`save` only writes the fragments modified since. Two instances
    working on disjoint fragments (two pods) never lose each other's entries.

    Args:
        path_template: Fragment path template (local path or S3 key).
        bucket: S3 bucket, or ``None`` for local storage.
        step: Step name recorded in each fragment (``"scores"``…).
        shard_of: Function giving the fragment label of a unit, recorded in the
            ``fragment`` field of the file (for readers; the path comes from
            the template).
        loader: JSON loader, a fresh :class:`~armature.freshness.storage.JsonLoader`
            by default; any object with the same methods and attributes is accepted.
        saver: JSON saver, a fresh :class:`~armature.freshness.storage.JsonSaver`
            by default; same remark.
        storage_options: S3 connection arguments forwarded to the loader and
            the saver (``endpoint_url``…); ``None`` relies on the environment.

    Examples:
        >>> registry = FreshnessRegistry(
        ...     "state/scores/{edition}.json", None, "scores",
        ...     shard_of=lambda unit: unit.get("edition"),
        ... )
        >>> registry.path_of(Unit.of(edition="E1"))
        'state/scores/E1.json'
    """

    # Initialisation
    def __init__(
        self,
        path_template: Any,
        bucket: Optional[str],
        step: str,
        shard_of: Callable[[Unit], str],
        *,
        loader: Optional[JsonLoader] = None,
        saver: Optional[JsonSaver] = None,
        storage_options: Optional[Mapping[str, Any]] = None,
    ) -> None:
        self.path_template = _posix(path_template)
        self.bucket = bucket
        self.step = step
        self.shard_of = shard_of
        self.loader = loader or JsonLoader()
        self.saver = saver or JsonSaver()
        self.storage_options = dict(storage_options or {})
        # Fragments chargés : chemin -> {clé d'unité -> entrée}
        self._fragments: Dict[str, Dict[str, RegistryEntry]] = {}
        # Libellé de fragment par chemin (champ « fragment » du fichier)
        self._fragment_names: Dict[str, str] = {}
        # Fragments modifiés depuis le dernier save()
        self._dirty: Set[str] = set()
        # Chemins effectivement lus (traçabilité du chargement paresseux)
        self.loaded_paths: List[str] = []

    # Chemin du fragment d'une unité
    def path_of(self, unit: Unit) -> str:
        """Return the fragment path of a unit.

        Args:
            unit: The unit.

        Returns:
            The template formatted with the unit's sanitised dimensions.

        Raises:
            KeyError: If the template names a dimension the unit lacks.
        """
        values = {name: sanitize_shard(value) for name, value in unit.dims}
        try:
            return self.path_template.format_map(values)
        except KeyError as exc:
            raise KeyError(
                f"Unit {unit.as_dict()} lacks dimension {exc} required by the "
                f"fragment template '{self.path_template}'"
            ) from exc

    # Lecture brute d'un document JSON
    def _read(self, path: str, bucket: Optional[str]) -> Optional[Any]:
        """Read a JSON document (``None`` when absent)."""
        return self.loader.load(path, bucket=bucket, missing_ok=True, **self.storage_options)

    # Chargement paresseux d'un fragment
    def _fragment(self, path: str) -> Dict[str, RegistryEntry]:
        """Return the entries of a fragment, loading it on first access."""
        if path not in self._fragments:
            data = self._read(path, self.bucket)
            self.loaded_paths.append(path)
            entries: Dict[str, RegistryEntry] = {}
            if isinstance(data, Mapping):
                for key, payload in (data.get("entries") or {}).items():
                    try:
                        entries[str(key)] = RegistryEntry.from_json(payload)
                    except (KeyError, TypeError, ValueError):
                        logger.warning("Entrée de registre illisible ignorée : %s[%s]", path, key)
            self._fragments[path] = entries
        return self._fragments[path]

    # Lecture de l'entrée d'une unité
    def get(self, unit: Unit) -> Optional[RegistryEntry]:
        """Return the entry of a unit.

        Args:
            unit: The unit.

        Returns:
            The entry, or ``None`` when the unit was never recorded.
        """
        return self._fragment(self.path_of(unit)).get(unit.key)

    # Insertion ou remplacement de l'entrée d'une unité
    def upsert(self, entry: RegistryEntry) -> None:
        """Insert or replace the entry of a unit (in memory until :meth:`save`).

        Args:
            entry: The new entry.
        """
        path = self.path_of(entry.unit)
        self._fragment(path)[entry.unit.key] = entry
        self._fragment_names[path] = self.shard_of(entry.unit)
        self._dirty.add(path)

    # Écriture des fragments modifiés
    def save(self) -> List[str]:
        """Write the fragments modified since the last call.

        Returns:
            Paths written, sorted.
        """
        written: List[str] = []
        for path in sorted(self._dirty):
            entries = self._fragments[path]
            document = {
                "schema_version": SCHEMA_VERSION,
                "step": self.step,
                "fragment": self._fragment_names.get(path, ""),
                "entries": {key: entries[key].to_json() for key in sorted(entries)},
            }
            self.saver.save(
                path, document, bucket=self.bucket, indent=2, ensure_ascii=False,
                **self.storage_options,
            )
            written.append(path)
        # Logging
        if written:
            logger.info("Registre '%s' : %d fragment(s) écrit(s)", self.step, len(written))
        self._dirty.clear()
        return written

    # Invalidation des empreintes enregistrées (recalcul à la passe suivante)
    def invalidate(
        self,
        names: Optional[Collection[str]] = None,
        scope: Optional["ForceSpec"] = None,
    ) -> List[Unit]:
        """Delete recorded fingerprints so that the next run recomputes the units.

        This is the procedure after fixing the implementation of a metric, a
        method or a step: the fingerprints do not digest the code, so the fix
        must be signalled. Deleting the fingerprint of the fixed names (rather
        than the whole entry) keeps the history of the unit
        (``last_computed``, ``upstream_watermark``) and makes the next run
        recompute it with the reason ``fingerprint``, which the downstream
        steps treat as a complete change of their input. The invalidation is
        persisted by :meth:`save`: a failed run leaves the units invalid and
        the next run retries them.

        Must not run while the step itself is running: a pod that already
        loaded a fragment would write it back with the old fingerprints.

        Args:
            names: Metric or method names whose fingerprint is deleted; a plain
                name also deletes its qualified keys (``mean`` deletes
                ``mean/inbound`` and ``mean/outbound``, see :func:`name_matches`).
                ``None`` deletes every fingerprint of the selected units.
            scope: Forcing specification whose scope filters select the
                units (see :meth:`ForceSpec.in_scope
                <armature.freshness.ForceSpec.in_scope>`; a filter on a
                dimension the unit does not have is ignored). ``None`` selects
                every unit.

        Returns:
            Units actually invalidated (those that held at least one of the
            fingerprints), sorted. Nothing is written until :meth:`save`, so a
            dry run simply skips it.

        Examples:
            >>> registry = FreshnessRegistry("{edition}.json", None, "demo", lambda u: u.key,
            ...                              loader=_EmptyLoader())
            >>> registry.upsert(RegistryEntry(Unit.of(edition="E1"), parse_instant("2026-01-01"),
            ...                               fingerprints={"m": "x", "n": "y"}))
            >>> [unit.key for unit in registry.invalidate({"m"})]
            ['E1']
            >>> registry.get(Unit.of(edition="E1")).fingerprints
            {'n': 'y'}
        """
        selected = [
            entry for entry in list(self._iter_known_entries())
            if scope is None or scope.in_scope(entry.unit)
        ]
        invalidated: List[Unit] = []
        for entry in selected:
            if names is None:
                kept: Dict[str, str] = {}
            else:
                kept = {
                    k: v for k, v in entry.fingerprints.items() if not name_matches(k, set(names))
                }
            if kept == entry.fingerprints:
                continue
            self.upsert(replace(entry, fingerprints=kept))
            invalidated.append(entry.unit)
        # Logging
        logger.info(
            "Registre '%s' : %d unité(s) invalidée(s) (empreintes %s)",
            self.step, len(invalidated), sorted(names) if names is not None else "toutes",
        )
        return sorted(invalidated)

    # Entrées connues : fragments listés et fragments déjà chargés
    def _iter_known_entries(self) -> Iterator[RegistryEntry]:
        """Iterate over every entry, including fragments only held in memory."""
        seen: Set[Unit] = set()
        for entry in self.iter_entries():
            seen.add(entry.unit)
            yield entry
        for entries in list(self._fragments.values()):
            for entry in list(entries.values()):
                if entry.unit not in seen:
                    seen.add(entry.unit)
                    yield entry

    # Liste des fichiers JSON des fragments sous un préfixe
    def _list_json_recursive(self, directory: str) -> List[str]:
        """List the candidate fragment files under a directory or S3 prefix.

        Locally, only the levels of the template are walked (one ``*`` per
        field); on S3, the prefix is listed without delimiter (every level),
        the caller filtering the keys on the template. Hidden files
        (atomic-write temporaries ``.tmp-*``) are skipped.

        Args:
            directory: Local directory or S3 prefix.

        Returns:
            Sorted POSIX paths (local) or object keys (S3).
        """
        if self.bucket is None:
            root = Path(directory or ".")
            if not root.is_dir():
                return []
            # Motif glob du modèle sous le répertoire statique (un « * » par champ) :
            # seuls les niveaux du modèle sont parcourus, jamais toute l'arborescence
            relative = self.path_template[len(directory):].lstrip("/") if directory else self.path_template
            glob = "".join(
                "*" if index % 2 else part for index, part in enumerate(_interleave(relative))
            )
            return sorted(
                f"{directory}/{_posix(child.relative_to(root))}" if directory else _posix(child)
                for child in root.glob(glob)
                if child.is_file() and not child.name.startswith(".")
            )
        # Connexion S3 paresseuse du chargeur (identifiants de l'environnement)
        if not hasattr(self.loader, "s3"):
            self.loader.connect(**self.storage_options)
        prefix = directory.rstrip("/") + "/" if directory else ""
        # Client boto3 du socle, ou système de fichiers s3fs d'un chargeur fourni par l'appelant
        if self.loader.s3_package == "boto3":
            keys: List[str] = []
            paginator = self.loader.s3.get_paginator("list_objects_v2")
            # Pas de délimiteur : les sous-préfixes (un niveau par dimension) sont parcourus
            for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
                keys.extend(obj["Key"] for obj in page.get("Contents", []))
        else:
            keys = [path.split("/", 1)[1] for path in self.loader.s3.find(f"{self.bucket}/{prefix}")]
        return sorted(
            key for key in keys
            if key.endswith(".json") and not key.rsplit("/", 1)[-1].startswith(".")
        )

    # Itération sur toutes les entrées (lecture aval)
    def iter_entries(self) -> Iterator[RegistryEntry]:
        """Iterate over every entry of the registry: all its fragments.

        Lists the files matching the template under its static prefix (the
        part before the first field), so a downstream step can read the whole
        state of an upstream step without knowing its units.

        Yields:
            Registry entries.
        """
        # Motif des chemins de fragments : un segment par champ du modèle
        pattern = re.compile(
            "".join(
                "[^/]+" if index % 2 else re.escape(part)
                for index, part in enumerate(_interleave(self.path_template))
            )
        )
        static = self.path_template.split("{", 1)[0]
        directory = static.rsplit("/", 1)[0] if "/" in static else ""
        if "{" in self.path_template:
            paths = [p for p in self._list_json_recursive(directory) if pattern.fullmatch(p)]
        else:
            paths = [self.path_template]

        for path in paths:
            yield from self._fragment(path).values()


# Fonction de découpage d'un modèle de chemin en parties fixes et champs
def _interleave(template: str) -> List[str]:
    """Split a path template into alternating literal parts and fields.

    Args:
        template: Path template (``"a/{x}/{y}.json"``).

    Returns:
        ``[literal, field, literal, field, …, literal]`` (even indices are
        literal text, odd indices field names).

    Examples:
        >>> _interleave("a/{x}/{y}.json")
        ['a/', 'x', '/', 'y', '.json']
    """
    return re.split(r"\{([^{}]*)\}", template)


# Chargeur JSON inerte (doctests et tests : registre vide sans I/O)
class _EmptyLoader(JsonLoader):
    """JSON loader returning nothing (every fragment is absent)."""

    def load(self, *args: Any, **kwargs: Any) -> None:  # type: ignore[override]
        return None

