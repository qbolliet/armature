"""Build of the documentation site of a project (``armature docs build``).

The site is built by ``mkdocs build``; the pages generated from the code and
the configuration are injected by the ``armature`` mkdocs plugin declared in
``mkdocs.yml`` (see :mod:`armature.docs_site.plugin`). Nothing needs a secret:
the datasets of the catalog open no connection when they are instantiated.
"""
# Importation des modules
# Modules de base
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

# Variables d'environnement de la construction : ni télémétrie Kedro, ni message d'aide
# de MLflow dans la sortie
BUILD_ENVIRONMENT: Dict[str, str] = {"KEDRO_DISABLE_TELEMETRY": "true", "MLFLOW_DISABLE_AGENT_HINT": "1"}
# Modules requis par la construction (extra `docs`)
REQUIRED_MODULES = ("mkdocs", "kedro_viz", "ruamel.yaml")


# Fonction de construction de la commande mkdocs
def build_command(config_file: Path, strict: bool = True) -> List[str]:
    """Return the ``mkdocs build`` command of a site.

    Args:
        config_file: The ``mkdocs.yml`` of the site.
        strict: Whether a warning (broken internal link, missing included
            file) fails the build.

    Returns:
        The command, run with the current interpreter.

    Examples:
        >>> build_command(Path("mkdocs.yml"))[-4:]
        ['build', '--config-file', 'mkdocs.yml', '--strict']
    """
    command = [sys.executable, "-m", "mkdocs", "build", "--config-file", config_file.as_posix()]
    if strict:
        command.append("--strict")
    return command


# Fonction de relevé des modules manquants
def missing_modules(modules: tuple = REQUIRED_MODULES) -> List[str]:
    """List the modules of the ``docs`` extra that are not installed.

    Args:
        modules: Module names to look for.

    Returns:
        The missing module names.

    Examples:
        >>> missing_modules(("sys",))
        []
    """
    missing = []
    for name in modules:
        try:
            found = importlib.util.find_spec(name) is not None
        except ModuleNotFoundError:
            # Paquet parent absent (`ruamel` pour `ruamel.yaml`)
            found = False
        if not found:
            missing.append(name)
    return missing


# Fonction de construction du site
def build_site(config_file: Path, strict: bool = True, environ: Optional[Dict[str, str]] = None) -> int:
    """Build the documentation site described by ``config_file``.

    Args:
        config_file: The ``mkdocs.yml`` of the site; mkdocs runs from its folder.
        strict: Whether a warning fails the build.
        environ: Environment of the build; the current one, telemetry off,
            when omitted.

    Returns:
        The exit code of ``mkdocs build``.

    Raises:
        FileNotFoundError: If ``config_file`` does not exist.
        ImportError: If the ``docs`` extra is not installed.
    """
    if not config_file.is_file():
        raise FileNotFoundError(f"{config_file} does not exist")
    missing = missing_modules()
    if missing:
        raise ImportError(f"missing modules for the documentation site ({', '.join(missing)}): install the `docs` extra")
    environment = {**os.environ, **BUILD_ENVIRONMENT} if environ is None else dict(environ)
    config_file = config_file.resolve()
    completed = subprocess.run(build_command(config_file, strict), cwd=config_file.parent, env=environment, check=False)
    return completed.returncode
