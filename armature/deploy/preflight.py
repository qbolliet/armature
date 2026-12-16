"""Pre-flight check of a deployment without DuckLake (``python -m armature.deploy.preflight``).

The library chart checks a deployment with the script ``preflight.py`` copied
into the chart of the project, which connects to PostgreSQL with ``psql`` and
lists S3 with DuckDB. With ``ducklake.enabled: false`` in the values, neither is
expected in the image: the pre-flight pod runs this module instead. It shares
the checks of the script that need no database (variables, MLflow) and lists S3
through the very connection of the freshness registries, so that a variable the
registries would miss is reported here first.

No value is ever printed. Each check prints one ``OK`` / ``KO`` / ``SKIP`` line;
the exit code is the number of failed checks (0: all passed).
"""
# Importation des modules
# Modules de base
import argparse
import sys
from typing import List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

# Modules du package
from armature.chart_files.preflight import check_mlflow, check_variables
from armature.freshness.storage import S3Storage


# Contrôle de S3
def check_s3(path: str, timeout: float) -> Tuple[bool, str]:
    """List an S3 prefix with the connection of the freshness registries.

    Args:
        path: S3 prefix (``s3://bucket/prefix``).
        timeout: Timeout in seconds.

    Returns:
        ``(passed, detail)``; the detail holds the error type only, or the name
        of the missing environment variable.
    """
    from botocore.config import Config

    location = urlsplit(path)
    try:
        # Une seule tentative : un échec doit être signalé dans le délai demandé
        config = Config(connect_timeout=timeout, read_timeout=timeout, retries={"total_max_attempts": 1})
        storage = S3Storage().connect(config=config)
        storage.s3.list_objects_v2(Bucket=location.netloc, Prefix=location.path.lstrip("/"), MaxKeys=1)
    except KeyError as error:
        return False, f"{error.args[0]} absente"
    except Exception as error:  # noqa: BLE001 - type d'erreur seul, sans message (URL, hôte)
        return False, type(error).__name__
    return True, ""


# Exécution des contrôles
def main(arguments: Optional[Sequence[str]] = None) -> int:
    """Run every check and print one line per check.

    Args:
        arguments: Command-line arguments; those of the process when ``None``.

    Returns:
        The number of failed checks.

    Examples:
        >>> main(["--required", "A_VARIABLE_NOBODY_SETS"])  # doctest: +SKIP
        KO   variable A_VARIABLE_NOBODY_SETS (absente ou vide)
    """
    parser = argparse.ArgumentParser(prog="python -m armature.deploy.preflight", description=__doc__.splitlines()[0])
    parser.add_argument("--required", default="", help="names of the required variables, separated by spaces")
    parser.add_argument("--s3-path", default="", help="S3 prefix to list (empty: check skipped)")
    parser.add_argument("--timeout", type=float, default=15.0, help="timeout of each network check, in seconds")
    options = parser.parse_args(arguments)

    results: List[Tuple[str, bool, str]] = check_variables(options.required.split())
    results.append(("MLflow /health", *check_mlflow(options.timeout)))
    if options.s3_path:
        results.append((f"S3 {options.s3_path}", *check_s3(options.s3_path, options.timeout)))
    else:
        print("SKIP S3 (preflight.s3Path vide)")
    failures = 0
    for label, passed, detail in results:
        failures += not passed
        print(f"{'OK ' if passed else 'KO '}  {label}{f' ({detail})' if detail else ''}")
    print(f"{len(results) - failures}/{len(results)} contrôles réussis")
    return failures


if __name__ == "__main__":
    sys.exit(main())
