"""Methodological lock: code changes that alter results recompute them automatically.

Freshness fingerprints digest the **parameters** of each methodological name
(a metric, a method, a step), not their **code**. A formula fix must
nevertheless recompute the results it altered. Rather than counting on someone
to invalidate the registries in production, the decision is taken once, when
the change is committed, and enforced by the CI:

- the project declares, for every methodological name, the code its values
  depend on: whole modules (``package.module``) or objects of a module
  (``package.module::Class``, nested names accepted). Sources are resolved by
  module name through :mod:`importlib`, so they may live in any installed
  package, not only in the project's repository;
- a versioned lock file records, per name, a digest of that code — of its
  **normalised syntax tree**, so that comments, docstrings and formatting never
  count — and a ``revision`` number;
- the project's lock test fails when a digest no longer matches, until the
  developer runs either ``<command> lock --bump NAME`` (the change alters the
  values: the revision is incremented) or ``<command> lock --accept NAME`` (it
  does not: only the digest is updated);
- the revision enters the fingerprint parameters of the name
  (:func:`revised`), only when positive, so that introducing the lock
  recomputes nothing. After a ``--bump``, the next scheduled run finds a
  different fingerprint and recomputes the name everywhere.

The module holds the mechanism only: the declarations, the lock path and the
command shown in the messages are arguments, gathered by
:class:`MethodologyLock`.
"""
# Importation des modules
from __future__ import annotations
# Modules de base
import argparse
import ast
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import importlib.util
from pathlib import Path
import sys
from typing import Any, Dict, Mapping, Optional, Sequence

# Modules de lecture du verrou
import yaml

# Clé de la révision ajoutée aux paramètres d'empreinte
REVISION_KEY = "methodology_revision"

# Séparateur entre le module et l'objet visé dans une source déclarée
SPEC_SEPARATOR = "::"

# Déclaration des sources : nom méthodologique -> sources `module[::objet]`
Sources = Mapping[str, Sequence[str]]
# Contenu d'un verrou : nom méthodologique -> {revision, code_hash, sources}
Lock = Mapping[str, Mapping[str, Any]]


# ──────────────────────────────────────────────────────────────────────
# Empreinte du code
# ──────────────────────────────────────────────────────────────────────

# Fonction de suppression des docstrings d'un arbre syntaxique
def _strip_docstrings(tree: ast.AST) -> ast.AST:
    """Remove the docstrings of a syntax tree, in place.

    Args:
        tree: Parsed tree.

    Returns:
        The same tree, without the leading string expressions of its modules,
        classes and functions (an emptied body gets a ``pass``).
    """
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = node.body
        if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
                and isinstance(body[0].value.value, str):
            node.body = body[1:] or [ast.Pass()]
    return tree


# Fonction de recherche d'une définition dans un module
def _find_definition(tree: ast.Module, qualname: str) -> ast.AST:
    """Return the class or function ``qualname`` (``Outer.Inner`` accepted).

    Args:
        tree: Parsed module.
        qualname: Dotted name of the definition inside the module.

    Returns:
        The node of the definition.

    Raises:
        KeyError: If the definition is absent.
    """
    scope: Sequence[ast.stmt] = tree.body
    found: Optional[ast.AST] = None
    for part in qualname.split("."):
        found = next(
            (
                node for node in scope
                if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == part
            ),
            None,
        )
        if found is None:
            raise KeyError(qualname)
        scope = getattr(found, "body", [])
    assert found is not None
    return found


# Fonction de lecture du code source d'un module, sans l'exécuter
def module_source(module: str) -> str:
    """Return the source code of a module, resolved by its import name.

    The module is located by :func:`importlib.util.find_spec`, then its source
    file is read (through its loader when the module has no file of its own):
    the module itself is not executed (its parent packages are imported, as
    for any submodule lookup).

    Args:
        module: Dotted import name, e.g. ``"json.decoder"``.

    Returns:
        The source code.

    Raises:
        ModuleNotFoundError: If the module cannot be found.
        ValueError: If the module has no Python source (built-in, compiled).

    Examples:
        >>> "class JSONDecoder" in module_source("json.decoder")
        True
    """
    spec = importlib.util.find_spec(module)
    if spec is None:
        raise ModuleNotFoundError(f"No module named {module!r}", name=module)
    # Fichier source du module : lu directement, car certains chargeurs (crochets
    # d'import des outils de test, par exemple) n'exposent pas `get_source`
    if spec.has_location and spec.origin and spec.origin.endswith(".py"):
        return importlib.util.decode_source(Path(spec.origin).read_bytes())
    loader = spec.loader
    source = loader.get_source(spec.name) if loader is not None and hasattr(loader, "get_source") else None
    if source is None:
        raise ValueError(f"Module {module!r} has no Python source to digest")
    return source


# Fonction d'empreinte d'une source déclarée
def source_hash(spec: str) -> str:
    """Digest of the normalised syntax tree of a module or one of its definitions.

    Comments, docstrings, blank lines and formatting do not change the digest;
    any change of code does.

    Args:
        spec: ``"package.module"`` or ``"package.module::Qualname"``.

    Returns:
        A 16-hex digest.

    Raises:
        ModuleNotFoundError: If the module cannot be found.
        KeyError: If the definition is absent from the module.

    Examples:
        >>> len(source_hash("armature.methodology::source_hash"))
        16
    """
    module, _, qualname = spec.partition(SPEC_SEPARATOR)
    tree = ast.parse(module_source(module))
    node = _find_definition(tree, qualname) if qualname else tree
    dumped = ast.dump(_strip_docstrings(node), include_attributes=False)
    return hashlib.sha256(dumped.encode("utf-8")).hexdigest()[:16]


# Fonction d'empreinte du code d'un nom méthodologique
def code_hash(name: str, sources: Sources) -> str:
    """Digest of all the code a methodological name depends on.

    The declared specs take part in the digest along with the digests of their
    code: renaming a source therefore changes it too.

    Args:
        name: Methodological name (a key of ``sources``).
        sources: Declaration of the sources of every name.

    Returns:
        A 16-hex digest of the digests of its sources, in declaration order.

    Raises:
        KeyError: If the name is not declared.

    Examples:
        >>> len(code_hash("lock", {"lock": ("armature.methodology::code_hash",)}))
        16
    """
    joined = "|".join(f"{spec}={source_hash(spec)}" for spec in sources[name])
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


# ──────────────────────────────────────────────────────────────────────
# Verrou
# ──────────────────────────────────────────────────────────────────────

# Fonction de lecture du verrou (mise en cache : lu une fois par processus et par fichier)
@lru_cache(maxsize=None)
def load_lock(path: Path) -> Dict[str, Dict[str, Any]]:
    """Read a methodological lock.

    Args:
        path: Lock file.

    Returns:
        Mapping ``name -> {"revision", "code_hash", "sources"}``; empty when
        the file is absent.

    Examples:
        >>> load_lock(Path("no-such-methodology.lock"))
        {}
    """
    if not Path(path).is_file():
        return {}
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return {str(name): dict(entry or {}) for name, entry in data.items()}


# Fonction de lecture de la révision d'un nom
def revision(name: str, lock: Lock) -> int:
    """Return the methodological revision of a name (0 when unknown).

    Args:
        name: Methodological name (metric, step…).
        lock: Lock read.

    Returns:
        The revision.

    Examples:
        >>> revision("HHI", {"HHI": {"revision": 2}}), revision("HHI", {})
        (2, 0)
    """
    entry = lock.get(name) or {}
    return int(entry.get("revision", 0) or 0)


# Fonction d'ajout de la révision aux paramètres d'une empreinte
def revised(name: str, params: Mapping[str, Any], lock: Lock) -> Dict[str, Any]:
    """Return fingerprint parameters extended by the revision of a name.

    The revision is added only when positive: introducing the lock leaves
    every fingerprint unchanged, and only a ``--bump`` makes a name stale.

    Args:
        name: Methodological name.
        params: Fingerprint parameters.
        lock: Lock read.

    Returns:
        A copy of ``params``, with ``methodology_revision`` when positive.

    Examples:
        >>> revised("HHI", {"a": 1}, lock={"HHI": {"revision": 2}})
        {'a': 1, 'methodology_revision': 2}
        >>> revised("HHI", {"a": 1}, lock={})
        {'a': 1}
    """
    extended = dict(params)
    value = revision(name, lock)
    if value > 0:
        extended[REVISION_KEY] = value
    return extended


# Fonction de détection des noms dont le code a changé
def stale_names(lock: Lock, sources: Sources) -> Dict[str, str]:
    """Return the names whose code digest differs from the lock.

    Args:
        lock: Lock read.
        sources: Declaration of the sources of every name.

    Returns:
        Mapping ``name -> reason`` (``changed``, ``new`` or ``removed``).

    Examples:
        >>> stale_names({"old": {}}, {"new": ("armature.methodology::revision",)})
        {'new': 'new', 'old': 'removed'}
    """
    stale: Dict[str, str] = {}
    for name in sources:
        if name not in lock:
            stale[name] = "new"
        elif (lock[name] or {}).get("code_hash") != code_hash(name, sources):
            stale[name] = "changed"
    for name in lock:
        if name not in sources:
            stale[name] = "removed"
    return stale


# Fonction de mise à jour du verrou
def update_lock(
    lock: Lock,
    sources: Sources,
    *,
    bump: Sequence[str] = (),
    accept: Sequence[str] = (),
) -> Dict[str, Dict[str, Any]]:
    """Record the decision taken on changed names.

    Args:
        lock: Current lock.
        sources: Declaration of the sources of every name.
        bump: Names whose values the change alters (revision incremented).
        accept: Names whose values it does not alter (digest only).

    Returns:
        The new lock. New names are added with revision 0, removed names
        dropped; the declared sources of every name are recorded.

    Raises:
        ValueError: If a name is unknown, or both bumped and accepted.

    Examples:
        >>> sources = {"R": ("armature.methodology::revision",)}
        >>> lock = update_lock({}, sources)
        >>> lock["R"]["revision"], lock["R"]["sources"]
        (0, ['armature.methodology::revision'])
        >>> update_lock(lock, sources, bump=["R"])["R"]["revision"]
        1
    """
    unknown = sorted((set(bump) | set(accept)) - set(sources))
    if unknown:
        raise ValueError(f"Unknown methodological names: {unknown}")
    both = sorted(set(bump) & set(accept))
    if both:
        raise ValueError(f"Names both bumped and accepted: {both}")
    updated: Dict[str, Dict[str, Any]] = {}
    for name, specs in sources.items():
        entry = dict(lock.get(name) or {})
        current = code_hash(name, sources)
        if name not in lock:
            entry = {"revision": 0, "code_hash": current}
        elif name in bump:
            entry["revision"] = int(entry.get("revision", 0) or 0) + 1
            entry["code_hash"] = current
        elif name in accept:
            entry["code_hash"] = current
        entry["sources"] = list(specs)
        updated[name] = {key: entry[key] for key in ("revision", "code_hash", "sources")}
    return updated


# En-tête du fichier de verrou (la commande de mise à jour est celle du projet)
_HEADER = """\
# Verrou méthodologique : NE PAS ÉDITER À LA MAIN.
# Généré par `{command} lock`. Pour chaque nom méthodologique :
#   - code_hash : empreinte de l'arbre syntaxique de son code (sans commentaires ni
#     docstrings), contrôlée par le test du verrou du projet ;
#   - revision : incrémentée par `lock --bump <nom>` quand une modification du code change
#     les valeurs ; elle entre dans les empreintes de fraîcheur, ce qui recalcule le nom
#     partout à la passe planifiée suivante. `lock --accept <nom>` (modification sans effet
#     sur les valeurs) ne met à jour que code_hash ;
#   - sources : modules (`paquet.module`) ou objets (`paquet.module::Objet`) dont dépendent
#     les valeurs du nom, résolus par leur nom d'import.
"""


# Fonction d'écriture du verrou
def write_lock(lock: Lock, path: Path, *, command: str) -> None:
    """Write a lock (sorted, with its explanatory header).

    Args:
        lock: Lock to write.
        path: Lock file.
        command: Command updating the lock, quoted in the header (e.g.
            ``"python -m my_project.methodology"``).
    """
    body = yaml.safe_dump(
        {name: dict(lock[name]) for name in sorted(lock)},
        sort_keys=False, allow_unicode=True, default_flow_style=False,
    )
    Path(path).write_text(_HEADER.format(command=command) + body, encoding="utf-8", newline="\n")
    load_lock.cache_clear()


# Message de la CI quand le verrou n'est pas à jour
def stale_message(stale: Mapping[str, str], *, command: str) -> str:
    """Explain what to do when the lock is out of date.

    Args:
        stale: Result of :func:`stale_names`.
        command: Command updating the lock, quoted in the instructions.

    Returns:
        The message.

    Examples:
        >>> print(stale_message({"HHI": "changed"}, command="python -m p.methodology"))
        Verrou méthodologique périmé : {'HHI': 'changed'}.
        Le code de ces noms a changé. Décider, pour chacun :
          - les valeurs changent  : python -m p.methodology lock --bump HHI
          - aucune valeur ne change : python -m p.methodology lock --accept HHI
    """
    changed = sorted(name for name, reason in stale.items() if reason == "changed")
    lines = [f"Verrou méthodologique périmé : {dict(sorted(stale.items()))}."]
    if changed:
        names = " ".join(changed)
        lines += [
            "Le code de ces noms a changé. Décider, pour chacun :",
            f"  - les valeurs changent  : {command} lock --bump {names}",
            f"  - aucune valeur ne change : {command} lock --accept {names}",
        ]
    if any(reason in {"new", "removed"} for reason in stale.values()):
        lines.append(f"Noms ajoutés ou retirés : {command} lock")
    return "\n".join(lines)


# Verrou d'un projet : fichier, déclarations et commande de mise à jour
@dataclass(frozen=True)
class MethodologyLock:
    """Methodological lock of a project: its file, its declared sources, its command.

    Args:
        path: Versioned lock file of the project.
        sources: Declaration ``name -> ("package.module[::Object]", …)``.
        command: Command running :func:`main` for this lock, quoted in the
            lock header and in the messages (e.g. ``"python -m p.methodology"``).

    Examples:
        >>> lock = MethodologyLock(
        ...     Path("no-such-methodology.lock"),
        ...     {"R": ("armature.methodology::revision",)},
        ...     "python -m p.methodology",
        ... )
        >>> lock.stale()
        {'R': 'new'}
        >>> lock.revised("R", {"a": 1})
        {'a': 1}
    """

    path: Path
    sources: Sources
    command: str

    def read(self) -> Dict[str, Dict[str, Any]]:
        """Read the lock file (cached; empty when absent).

        Returns:
            The lock content.
        """
        return load_lock(Path(self.path))

    def revised(self, name: str, params: Mapping[str, Any]) -> Dict[str, Any]:
        """Extend fingerprint parameters by the revision of a name (see :func:`revised`).

        Args:
            name: Methodological name.
            params: Fingerprint parameters.

        Returns:
            A copy of ``params``, with ``methodology_revision`` when positive.
        """
        return revised(name, params, self.read())

    def stale(self) -> Dict[str, str]:
        """Return the names whose code no longer matches the lock (see :func:`stale_names`).

        Returns:
            Mapping ``name -> reason``.
        """
        return stale_names(self.read(), self.sources)

    def message(self, stale: Mapping[str, str]) -> str:
        """Explain what to do about stale names (see :func:`stale_message`).

        Args:
            stale: Stale names and their reason.

        Returns:
            The message.
        """
        return stale_message(stale, command=self.command)

    def update(self, *, bump: Sequence[str] = (), accept: Sequence[str] = ()) -> Dict[str, Dict[str, Any]]:
        """Record a decision and write the lock file.

        Args:
            bump: Names whose values the change alters.
            accept: Names whose values it does not alter.

        Returns:
            The lock written.

        Raises:
            ValueError: If a name is unknown, or both bumped and accepted.
        """
        updated = update_lock(self.read(), self.sources, bump=bump, accept=accept)
        write_lock(updated, Path(self.path), command=self.command)
        return updated


# ──────────────────────────────────────────────────────────────────────
# Ligne de commande
# ──────────────────────────────────────────────────────────────────────

# Point d'entrée de la ligne de commande
def main(argv: Optional[Sequence[str]], *, lock: MethodologyLock) -> int:
    """Check or update a methodological lock.

    ``check`` exits 1 when the lock is out of date; ``lock`` records the
    decision (``--bump`` / ``--accept``) and refuses to leave a changed name
    undecided.

    Args:
        argv: Command-line arguments (``sys.argv[1:]`` when ``None``).
        lock: Lock of the project.

    Returns:
        The exit code.
    """
    parser = argparse.ArgumentParser(prog=lock.command)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="Vérifier que le verrou est à jour")
    lock_parser = commands.add_parser("lock", help="Enregistrer la décision sur les noms modifiés")
    lock_parser.add_argument("--bump", nargs="*", default=[], help="Noms dont les valeurs changent")
    lock_parser.add_argument("--accept", nargs="*", default=[], help="Noms dont les valeurs ne changent pas")
    args = parser.parse_args(argv)

    stale = lock.stale()
    if args.command == "check":
        if stale:
            print(lock.message(stale), file=sys.stderr)
            return 1
        print("Verrou méthodologique à jour.")
        return 0

    # Toute modification doit être tranchée explicitement
    undecided = sorted(
        name for name, reason in stale.items()
        if reason == "changed" and name not in set(args.bump) | set(args.accept)
    )
    if undecided:
        print(lock.message({name: "changed" for name in undecided}), file=sys.stderr)
        return 1
    updated = lock.update(bump=args.bump, accept=args.accept)
    for name in args.bump:
        print(f"{name} : révision {updated[name]['revision']} (recalcul à la prochaine passe)")
    return 0
