"""Command-line interface of armature (``armature``).

Commands that act on the files of a project rather than on a Kedro session:

* ``armature chart sync [--check] CHART`` — copies into the backend Helm chart
  of a project the files shipped by armature (pre-flight script, values
  schema); ``--check`` only reports stale copies (exit code 1);
* ``armature docs build`` — builds the documentation site with mkdocs and the
  ``armature`` plugin (generated pages injected, never written into ``docs/``);
* ``armature platform check [FRAGMENT]`` — checks the fragment of a platform
  repository (``deploy/platform/``) against the versioned schema of the
  contract and its rendering rules (exit code 1 on any error).

The Kedro commands of a project (``kedro <namespace> …``) are built by
:mod:`armature.kedro.cli`.
"""
# Importation des modules
# Modules de base
from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional, Sequence

import click


# Groupe de commandes
@click.group(name="armature")
def cli() -> None:
    """Tools of the projects built on armature."""


# Groupe des commandes des charts
@cli.group(name="chart")
def chart() -> None:
    """Helm charts of a project."""


# Commande de copie des fichiers du socle dans un chart
@chart.command(name="sync")
@click.argument("chart_dir", type=click.Path(file_okay=False, path_type=Path))
@click.option("--check", is_flag=True, help="Only report stale copies (exit code 1), write nothing.")
def chart_sync(chart_dir: Path, check: bool) -> None:
    """Copy the files shipped by armature into the backend chart CHART_DIR.

    The pre-flight script (files/armature/preflight.py) and the values schema
    (values.schema.json) of the armature-pipeline library must be files of the
    project chart, which the library templates read.

    Raises:
        click.ClickException: If CHART_DIR is not a chart, or, with --check,
            if a copy is stale.
    """
    from armature.deploy.chart import stale_files, sync_chart

    try:
        if check:
            stale = stale_files(chart_dir)
            if stale:
                raise click.ClickException(
                    f"stale copies in {chart_dir}: {', '.join(stale)} (run `armature chart sync {chart_dir}`)"
                )
            click.echo(f"{chart_dir}: files of armature up to date.")
            return
        rewritten = sync_chart(chart_dir)
    except FileNotFoundError as error:
        raise click.ClickException(str(error)) from error
    for relative in rewritten:
        click.echo(f"Written {chart_dir / relative}")
    if not rewritten:
        click.echo(f"{chart_dir}: files of armature up to date.")


# Groupe des commandes de la documentation
@cli.group(name="docs")
def docs() -> None:
    """Documentation site of a project."""


# Commande de construction du site
@docs.command(name="build")
@click.option(
    "--config-file", "-f", "config_file", default="mkdocs.yml", show_default=True,
    type=click.Path(dir_okay=False, path_type=Path), help="mkdocs configuration of the site.",
)
@click.option("--strict/--no-strict", default=True, show_default=True, help="Fail on any warning of mkdocs.")
def docs_build(config_file: Path, strict: bool) -> None:
    """Build the documentation site (mkdocs and the armature plugin).

    Raises:
        click.ClickException: If the configuration is missing, the docs extra
            is not installed or the build fails.
    """
    from armature.docs_site.build import build_site

    try:
        code = build_site(config_file, strict=strict)
    except (FileNotFoundError, ImportError) as error:
        raise click.ClickException(str(error)) from error
    if code != 0:
        raise click.ClickException(f"mkdocs build failed (exit code {code})")
    click.echo(f"Site built from {config_file}.")


# Groupe des commandes du dépôt plateforme
@cli.group(name="platform")
def platform() -> None:
    """Fragment of a platform repository (deploy/platform/)."""


# Commande de contrôle d'un fragment
@platform.command(name="check")
@click.argument(
    "fragment", required=False, default="deploy/platform",
    type=click.Path(file_okay=False, path_type=Path),
)
def platform_check(fragment: Path) -> None:
    """Check that FRAGMENT can be copied as is into a platform repository.

    FRAGMENT (deploy/platform by default) holds project.yaml and its value
    files. The check applies the schema of its contract version, shipped with
    armature, then the rules the platform only enforces at rendering: closed
    list of ${...} variables, only in instanceValues and api; value files
    present and cited; databases owned by declared roles; exposed catalogs on
    declared databases; unique releases, hosts and databases.

    Raises:
        click.ClickException: If the fragment holds at least one error.
    """
    from armature.deploy.platform import fragment_errors

    errors = fragment_errors(fragment)
    if errors:
        raise click.ClickException(f"{len(errors)} error(s) in {fragment}:\n  " + "\n  ".join(errors))
    click.echo(f"{fragment}: conforms to the platform contract.")


# Point d'entrée de la console
def main(args: Optional[Sequence[str]] = None) -> None:
    """Run the ``armature`` console.

    Args:
        args: Command-line arguments; ``sys.argv[1:]`` when omitted.

    Examples:
        >>> from click.testing import CliRunner
        >>> sorted(cli.commands)
        ['chart', 'docs', 'platform']
    """
    cli.main(args=list(sys.argv[1:] if args is None else args), prog_name="armature")
