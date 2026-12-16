"""Optional dependencies of the package: explicit error when an extra is missing.

The core of armature (freshness, tracking, Kedro integration, Argo rendering,
Helm charts) installs neither DuckDB nor ``statflows``. The features that need
them live in modules of their own and belong to an **extra** the project
installs on purpose:

* ``ducklake`` — DuckLake tables, cursors, serving publication, maintenance;
* ``downloads`` — download step and API clients of ``statflows`` (it includes
  ``ducklake``: the downloads are written into a DuckLake table).

:func:`requires_extra` wraps the imports of these packages, so that a missing
one is reported with the extra to install instead of a bare module name.
"""
# Importation des modules
# Modules de base
from contextlib import contextmanager
from typing import Iterator


# Gestionnaire de contexte des imports d'un extra
@contextmanager
def requires_extra(extra: str) -> Iterator[None]:
    """Translate a failed import into an error naming the extra to install.

    The error is a plain ``ImportError``, never a ``ModuleNotFoundError``: Kedro
    swallows the latter while it resolves the class of a dataset, and would
    report a misspelt class instead of the missing package.

    Args:
        extra: Name of the extra providing the packages imported in the block.

    Yields:
        Nothing.

    Raises:
        ImportError: If an import of the block fails; the original error is
            its cause.

    Examples:
        >>> with requires_extra("ducklake"):
        ...     import a_missing_package
        Traceback (most recent call last):
        ...
        ImportError: No module named 'a_missing_package': install armature with its 'ducklake' extra (armature[ducklake])
    """
    try:
        yield
    except ImportError as exc:
        raise ImportError(f"{exc}: install armature with its '{extra}' extra (armature[{extra}])") from exc
