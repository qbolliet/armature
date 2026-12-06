"""Copies, in the backend Helm chart of a project, of the files shipped by armature.

The backend chart of a project includes the templates of the ``armature-pipeline``
library chart. A library chart is evaluated in the context of the chart that
includes it, so the files its templates read (the pre-flight script mounted in
a ConfigMap) must be files of the project chart. They are shipped in the
``armature`` package (``armature/chart_files/``) and copied into the chart:

* ``preflight.py`` → ``<chart>/files/armature/preflight.py``;
* ``values.schema.json`` → ``<chart>/values.schema.json`` (validation of the
  values of the project chart by Helm).

:func:`sync_chart` replaces the copies, :func:`stale_files` lists those that
differ from the installed package: a check in continuous integration keeps the
chart in step with the version of armature the project depends on.
"""
# Importation des modules
# Modules de base
from __future__ import annotations

from importlib import resources
from pathlib import Path
from typing import Dict, List, Mapping, Optional

# Dossier des fichiers livrés aux charts, dans le paquet
CHART_FILES_PACKAGE = "armature"
CHART_FILES_FOLDER = "chart_files"
# Copies dans le chart du projet : fichier du paquet → chemin relatif au chart
CHART_COPIES: Dict[str, str] = {
    "preflight.py": "files/armature/preflight.py",
    "values.schema.json": "values.schema.json",
}


# Fonction de lecture des fichiers livrés par le paquet
def chart_files() -> Dict[str, bytes]:
    """Return the files to copy into a project chart, read from the installed package.

    Returns:
        Path relative to the chart → content.

    Raises:
        FileNotFoundError: If a shipped file is missing from the package.

    Examples:
        >>> sorted(chart_files())
        ['files/armature/preflight.py', 'values.schema.json']
    """
    folder = resources.files(CHART_FILES_PACKAGE).joinpath(CHART_FILES_FOLDER)
    copies: Dict[str, bytes] = {}
    for source, target in CHART_COPIES.items():
        entry = folder.joinpath(source)
        if not entry.is_file():
            raise FileNotFoundError(f"{CHART_FILES_PACKAGE}/{CHART_FILES_FOLDER}/{source} is missing from the package")
        copies[target] = entry.read_bytes()
    return copies


# Fonction de relevé des copies périmées
def stale_files(chart: Path, expected: Optional[Mapping[str, bytes]] = None) -> List[str]:
    """List the copies of a chart that are missing or differ from the package.

    Args:
        chart: Directory of the project chart (holding ``Chart.yaml``).
        expected: Path relative to the chart → expected content; the files
            of the installed package (:func:`chart_files`) when omitted.

    Returns:
        The stale paths, relative to the chart, sorted.

    Raises:
        FileNotFoundError: If ``chart`` holds no ``Chart.yaml``.

    Examples:
        >>> import tempfile
        >>> folder = Path(tempfile.mkdtemp())
        >>> _ = (folder / "Chart.yaml").write_text("name: x", encoding="utf-8")
        >>> stale_files(folder, {"files/a.txt": b"a"})
        ['files/a.txt']
    """
    _check_chart(chart)
    files = chart_files() if expected is None else expected
    stale = []
    for relative, content in files.items():
        path = chart / relative
        if not path.is_file() or path.read_bytes() != content:
            stale.append(relative)
    return sorted(stale)


# Fonction de copie des fichiers livrés dans le chart
def sync_chart(chart: Path, expected: Optional[Mapping[str, bytes]] = None) -> List[str]:
    """Replace the copies of a chart by the files of the package.

    Args:
        chart: Directory of the project chart (holding ``Chart.yaml``).
        expected: Path relative to the chart → content; the files of the
            installed package (:func:`chart_files`) when omitted.

    Returns:
        The rewritten paths, relative to the chart, sorted (empty when the
        chart was up to date).

    Raises:
        FileNotFoundError: If ``chart`` holds no ``Chart.yaml``.

    Examples:
        >>> import tempfile
        >>> folder = Path(tempfile.mkdtemp())
        >>> _ = (folder / "Chart.yaml").write_text("name: x", encoding="utf-8")
        >>> sync_chart(folder, {"files/a.txt": b"a"}), (folder / "files/a.txt").read_text()
        (['files/a.txt'], 'a')
    """
    files = chart_files() if expected is None else expected
    rewritten = stale_files(chart, files)
    for relative in rewritten:
        path = chart / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        # Écriture binaire : copie à l'octet près (fins de ligne comprises), condition de
        # l'égalité contrôlée par `stale_files`
        path.write_bytes(files[relative])
    return rewritten


# Fonction de vérification du dossier d'un chart
def _check_chart(chart: Path) -> None:
    """Raise unless ``chart`` is a Helm chart directory."""
    if not (chart / "Chart.yaml").is_file():
        raise FileNotFoundError(f"{chart} is not a Helm chart (no Chart.yaml)")
