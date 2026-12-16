"""Identity of the current execution, read from the environment of the process.

Argo Workflows gives every pod the identifier of its workflow (``WORKFLOW_ID``).
The steps record it on what they write, which ties a result back to the
execution that produced it.
"""
# Importation des modules
# Modules de base
import os
from typing import Mapping, Optional


# Fonction de lecture de l'identifiant d'exécution Argo
def workflow_run_id(environ: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """Return the Argo workflow id recorded on what the steps write (DuckLake snapshots…).

    Args:
        environ: Environment mapping; ``os.environ`` when ``None``.

    Returns:
        ``WORKFLOW_ID`` when defined and not empty, else ``None`` (local run:
        the write stays valid, without run identifier).

    Examples:
        >>> workflow_run_id({"WORKFLOW_ID": "wf-1"}), workflow_run_id({})
        ('wf-1', None)
    """
    # Environnement par défaut : celui du processus
    env = os.environ if environ is None else environ
    return env.get("WORKFLOW_ID") or None
