"""Entry point of the pods: ``python -m <package> --env <env> --nodes <node> --params …``.

``kedro run`` resolves to the command of argo-kedro, which ignores
``--params``: the pods call the ``run`` command of the project instead, found
by Kedro in ``<package>.cli``.
"""
# Importation des modules
# Modules de base
import sys
from pathlib import Path
from typing import Any

# Kedro
from kedro.framework.cli.utils import find_run_command
from kedro.framework.project import configure_project


# Fonction principale
def main(*args: Any, **kwargs: Any) -> Any:
    """Run the ``run`` command of the project.

    Args:
        *args: Arguments of the command (``sys.argv`` when empty).
        **kwargs: Options of the click command.

    Returns:
        The result of the command (interactive session only).
    """
    package_name = Path(__file__).parent.name
    configure_project(package_name)
    # Mode autonome hors session interactive : code de sortie transmis au shell
    interactive = hasattr(sys, "ps1")
    kwargs["standalone_mode"] = not interactive
    run = find_run_command(package_name)
    return run(*args, **kwargs)


if __name__ == "__main__":
    main()
