"""Commands of a Kedro project built on :mod:`armature`: ``kedro <namespace> …``.

Kedro loads the ``cli`` group of ``<package>.cli`` and adds its commands to the
project commands of the ``kedro`` CLI. A project builds that group with
:func:`make_cli`, from its namespace and its declarations:

* ``run`` — runs a pipeline with the fused-task runner of argo-kedro;
* ``config-check`` — compares the catalog to what the parameters expect, then
  runs the project's own configuration checks;
* ``render-argo`` — renders the Argo DAG data files of the Helm chart;
* ``docs-config`` — generates the parameter reference page;
* ``methodology`` — checks or updates the methodological lock (when the
  project declares one);
* ``invalidate-freshness`` — invalidates fingerprints of a freshness registry
  (when the project declares its invalidable steps);
* ``api-fragment`` — writes, or checks with ``--check``, the block of the
  platform fragment that exposes catalogs of the project to a shared read API
  (when the project declares that exposure).

The module also defines the ``run`` command executed by ``python -m
<package>``: Kedro's ``find_run_command`` looks for a ``run`` attribute in
``<package>.cli``, so the project module imports it. ``kedro run`` itself always
resolves to the command of argo-kedro: Kedro gives the global commands of the
plugins precedence over the project commands, and that command ignores
``--params``. The pods of the Argo workflow therefore call ``python -m
<package> --pipeline … --nodes … --env … --params …``.
"""
# Importation des modules
# Modules de base
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple

# CLI
import click
from kedro.framework.cli.utils import _split_params, split_node_names

# Contrôle de configuration propre au projet : (paramètres, sections de configuration lues
# par clé, soit le chargeur de configuration Kedro) -> écarts
ConfigCheck = Callable[[Mapping[str, Any], Any], Sequence[str]]
# Attendus du catalogue dérivés des paramètres : paramètres -> {dataset: attendu}
ExpectedDatasets = Callable[[Mapping[str, Any]], Mapping[str, Any]]

# Page de référence des paramètres, relative à la racine du projet
DOCS_CONFIG_PAGE = Path("docs") / "configuration.md"


# Commande d'exécution du projet (python -m <paquet>, kedro <namespace> run)
@click.command(name="run")
@click.option("--pipeline", "-p", "pipeline", default="__default__", help="Name of the pipeline to run.")
@click.option(
    "--env", "-e", "env", default=None,
    help="Kedro environment (KEDRO_ENV, else the default run environment, when omitted).",
)
@click.option(
    "--nodes", "-n", "node_names", type=str, default="", callback=split_node_names,
    help="Comma-separated names of the nodes (or fused tasks) to run.",
)
@click.option(
    "--params", "params", type=click.UNPROCESSED, default="", callback=_split_params,
    help=(
        "Runtime parameters 'key=value' separated by ','; inside a value, separate the "
        "items with ';' (e.g. runtime.FORCE_STEPS=a;b)."
    ),
)
def run(pipeline: str, env: Optional[str], node_names: List[str], params: Dict[str, Any]) -> None:
    """Run a pipeline (or some of its tasks) with the fused-task runner of argo-kedro.

    Same behaviour as ``kedro run`` of argo-kedro (a fused task runs its inner
    nodes in one session), plus the runtime parameters of ``--params``, given
    to the session so that the nodes and the hooks read them (one-off forcing,
    tag ``forced`` of the MLflow run).

    Args:
        pipeline: Name of the registered pipeline.
        env: Kedro environment.
        node_names: Names of the nodes to run (all when empty).
        params: Runtime parameters, as a nested mapping.

    Examples:
        $ python -m my_project --pipeline __default__ --nodes maintain_ducklake --env test
        $ kedro my run --nodes fit_model --params "runtime.FORCE_STEPS=fit"
    """
    from argo_kedro.runners import FusedRunner
    from kedro.framework.session import KedroSession
    from kedro.framework.startup import bootstrap_project

    from armature.kedro.config import project_path, resolve_env

    root = project_path()
    bootstrap_project(root)
    with KedroSession.create(project_path=root, env=resolve_env(env), runtime_params=params or None) as session:
        # Réglages du runner lus dans argo.yml (hook d'argo-kedro)
        context = session.load_context()
        runner = FusedRunner(pipeline_name=pipeline, use_memory_datasets=context.argo.runner.use_memory_datasets)
        session.run(pipeline_names=[pipeline], node_names=node_names or None, runner=runner)


# Contexte Kedro d'un environnement, sans exécution
@contextmanager
def _project_context(env: Optional[str]) -> Iterator[Tuple[str, Any]]:
    """Open a Kedro session of the project and yield its environment and context.

    No connection is opened and no secret is needed: the datasets of the
    catalog connect only when they are used.
    """
    from kedro.framework.session import KedroSession
    from kedro.framework.startup import bootstrap_project

    from armature.kedro.config import project_path, resolve_env

    root = project_path()
    bootstrap_project(root)
    environment = resolve_env(env)
    with KedroSession.create(project_path=root, env=environment) as session:
        yield environment, session.load_context()


# Libellé relatif d'un dossier (affichage dans la page générée)
def _relative_label(folder: Path, root: Path) -> str:
    """Return ``folder`` relative to ``root`` (POSIX separators), else as given.

    Args:
        folder: Folder to display.
        root: Project root.

    Returns:
        The displayed folder path.

    Examples:
        >>> _relative_label(Path("/repo/conf/base"), Path("/repo"))
        'conf/base'
    """
    try:
        return folder.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return folder.as_posix()


# Commande de contrôle de la configuration
def _config_check_command(
    expected_datasets: Optional[ExpectedDatasets], extra_checks: Sequence[ConfigCheck]
) -> click.Command:
    """Build the ``config-check`` command of a project."""

    @click.command(name="config-check")
    @click.option(
        "--env", "-e", "env", default=None,
        help="Kedro environment to check (KEDRO_ENV, else the default run environment, when omitted).",
    )
    def config_check(env: Optional[str]) -> None:
        """Check that the catalog designates the tables and registries of the parameters.

        Loads the project configuration of the environment (no connection, no
        secret needed), instantiates the catalog and compares every dataset the
        project expects to what the parameters designate, then runs the
        configuration checks of the project.

        Raises:
            click.ClickException: If at least one dataset or check differs.
        """
        from armature.kedro.config_check import catalog_mismatches

        with _project_context(env) as (environment, context):
            parameters = context.config_loader["parameters"]
            expected = dict(expected_datasets(parameters)) if expected_datasets is not None else {}
            mismatches = catalog_mismatches(context.catalog, expected)
            for check in extra_checks:
                mismatches.extend(check(parameters, context.config_loader))
        if mismatches:
            raise click.ClickException(
                f"{len(mismatches)} catalog / parameters mismatch(es) in environment "
                f"'{environment}':\n  " + "\n  ".join(mismatches)
            )
        click.echo(f"Environment '{environment}': {len(expected)} datasets consistent with the parameters.")

    return config_check


# Commande de rendu des données du DAG Argo
def _render_argo_command(namespace: str) -> click.Command:
    """Build the ``render-argo`` command of a project."""

    @click.command(name="render-argo")
    @click.option(
        "--env", "-e", "envs", multiple=True,
        help="Kedro environment to render (repeatable); workflow.chart_environments of argo.yml when omitted.",
    )
    @click.option(
        "--output-dir", "output_dir", default=None, type=click.Path(file_okay=False, path_type=Path),
        help="Destination folder (helm/<workflow.chart>/files at the project root when omitted).",
    )
    @click.option(
        "--check", is_flag=True, default=False,
        help="Write nothing; fail with the diff if the files differ from the rendering.",
    )
    def render_argo(envs: Tuple[str, ...], output_dir: Optional[Path], check: bool) -> None:
        """Render the Argo DAG data files of the Helm chart of the project.

        The DAG of each entry point declared in ``argo.yml`` is computed from the
        Kedro pipelines of each environment and written as ``dag-<env>.yaml``;
        the chart templates add the deployment settings. The output is
        deterministic, so that the versioned files can be checked against the
        code (``--check``, run in CI).

        Raises:
            click.ClickException: With ``--check``, if a file differs or is missing.
        """
        from armature.deploy.config import chart_name
        from armature.deploy.render import default_output_dir, diff_files, render_files, write_files
        from armature.kedro.config import project_path

        folder = output_dir if output_dir is not None else project_path() / default_output_dir(chart_name())
        files = render_files(envs or None, namespace=namespace)
        if check:
            differences = diff_files(files, folder)
            if differences:
                for diff in differences.values():
                    click.echo(diff)
                raise click.ClickException(
                    f"{len(differences)} DAG data file(s) out of date in {folder}: "
                    f"run `kedro {namespace} render-argo` and commit the result."
                )
            click.echo(f"{len(files)} DAG data files up to date in {folder}.")
            return
        for path in write_files(files, folder):
            click.echo(f"Written {path}")

    return render_argo


# Commande de génération de la page de référence des paramètres
def _docs_config_command(namespace: str) -> click.Command:
    """Build the ``docs-config`` command of a project."""

    @click.command(name="docs-config")
    @click.option(
        "--source-dir", "source_dir", default=None, type=click.Path(file_okay=False, path_type=Path),
        help="Folder holding the parameters_*.yml files (base environment of the configuration when omitted).",
    )
    @click.option(
        "--output", "output", default=None, type=click.Path(dir_okay=False, path_type=Path),
        help="Markdown file to write (docs/configuration.md at the project root when omitted).",
    )
    @click.option(
        "--max-value-length", "max_value_length", default=160, show_default=True, type=click.IntRange(min=10),
        help="Maximum number of characters displayed for a value (longer values are cut).",
    )
    def docs_config(source_dir: Optional[Path], output: Optional[Path], max_value_length: int) -> None:
        """Generate the parameter reference page of the documentation site.

        Reads the ``parameters_*.yml`` files of the base configuration and writes
        a Markdown page with one table per root key: dotted key, value and the
        YAML comment written above the key. Needs ``ruamel.yaml``, to read the
        comments.

        Raises:
            click.ClickException: If the folder holds no parameter file or ``ruamel.yaml`` is missing.
        """
        from armature.kedro.config import conf_source_path, project_path, project_settings_module
        from armature.kedro.docs_config import build_configuration_page

        root = project_path()
        base_env = str(project_settings_module().CONFIG_LOADER_ARGS["base_env"])
        folder = source_dir if source_dir is not None else conf_source_path() / base_env
        target = output if output is not None else root / DOCS_CONFIG_PAGE
        try:
            page = build_configuration_page(
                folder, max_value_length=max_value_length, source_label=_relative_label(folder, root),
                command=f"kedro {namespace} docs-config",
            )
        except (FileNotFoundError, ImportError) as error:
            raise click.ClickException(str(error)) from error
        target.parent.mkdir(parents=True, exist_ok=True)
        # Fins de ligne LF : sortie identique sous Windows et sous Linux
        target.write_text(page, encoding="utf-8", newline="\n")
        click.echo(f"Written {target}")

    return docs_config


# Commande du verrou méthodologique
def _methodology_command(lock: Any) -> click.Command:
    """Build the ``methodology`` command, a front of :func:`armature.methodology.main`."""

    # Arguments transmis tels quels au mécanisme du verrou (`check`, `lock --bump A B`) :
    # ses options à plusieurs valeurs n'ont pas d'équivalent dans click
    @click.command(
        name="methodology",
        context_settings={"ignore_unknown_options": True, "allow_extra_args": True, "help_option_names": []},
    )
    @click.argument("arguments", nargs=-1, type=click.UNPROCESSED)
    def methodology(arguments: Tuple[str, ...]) -> None:
        """Check or update the methodological lock of the project.

        ``check`` exits 1 when the lock is out of date; ``lock --bump NAME…``
        (the change alters the values: the revision is incremented) or
        ``lock --accept NAME…`` (it does not: only the digest is updated)
        records the decision.
        """
        from armature.methodology import main

        code = main(list(arguments), lock=lock)
        if code:
            click.get_current_context().exit(code)

    return methodology


# Commande d'invalidation des empreintes de fraîcheur
def _invalidate_command(invalidation: Any) -> click.Command:
    """Build the ``invalidate-freshness`` command from the declarations of the project."""
    from armature.kedro.invalidation import invalidate

    filter_options = [
        click.Option(
            [f"--{scope_filter.name}", f"scope_{scope_filter.name}"], default="",
            help=(
                f"Values of the scope filter '{scope_filter.name}' (',' or ';' separated), for the "
                f"steps whose units have a dimension among {list(scope_filter.dimensions)}."
            ),
        )
        for scope_filter in invalidation.scope_filters
    ]

    def callback(
        env: Optional[str], step: str, metrics: str, dry_run: bool, reset_cursor: bool, **scope: str
    ) -> None:
        with _project_context(env) as (_, context):
            parameters = context.config_loader["parameters"]
            try:
                outcome = invalidate(
                    invalidation, step,
                    load=context.catalog.load,
                    parameters=parameters,
                    names=[metrics],
                    scope={name.removeprefix("scope_"): value for name, value in scope.items()},
                    dry_run=dry_run,
                    reset_cursor=reset_cursor,
                )
            except ValueError as error:
                raise click.UsageError(str(error)) from error
        for line in outcome.lines():
            click.echo(line)

    return click.Command(
        name="invalidate-freshness",
        callback=callback,
        params=[
            click.Option(
                ["--env", "-e", "env"], default=None,
                help="Kedro environment (KEDRO_ENV, else the default run environment, when omitted).",
            ),
            click.Option(
                ["--step", "step"], required=True, type=click.Choice(list(invalidation.step_names)),
                help="Step whose registry is invalidated.",
            ),
            click.Option(
                ["--metrics", "metrics"], default="",
                help="Names whose fingerprint is deleted (',' or ';' separated); default: all.",
            ),
            *filter_options,
            click.Option(["--dry-run", "dry_run"], is_flag=True, default=False, help="List the units without writing."),
            click.Option(
                ["--reset-cursor", "reset_cursor"], is_flag=True, default=False,
                help=(
                    "Invalidate the DuckLake cursors of the step instead of fingerprints: its next run "
                    "re-reads all its sources (full recomputation)."
                ),
            ),
        ],
        help=(
            "Invalidate recorded fingerprints so that the next run of the step recomputes the "
            "units (procedure after fixing an implementation)."
        ),
    )


# Commande du bloc d'exposition du fragment plateforme
def _api_fragment_command(namespace: str, exposure: Any) -> click.Command:
    """Build the ``api-fragment`` command from the exposure declared by the project."""
    names = [environment for environment, _ in exposure.targets]

    @click.command(name="api-fragment")
    @click.option(
        "--env", "-e", "env", default=None,
        help=(
            "Kedro environment whose parameters describe the exposed catalogs "
            f"(one of {', '.join(names)}); default: "
            + ("all of them." if len(names) > 1 else f"{names[0]}.")
        ),
    )
    @click.option("--check", is_flag=True, help="Only report a stale block (exit code 1), write nothing.")
    def api_fragment(env: Optional[str], check: bool) -> None:
        """Write the exposure block of the platform fragment from the parameters.

        The block (environments.<env>.api.catalogs of deploy/platform/project.yaml)
        lies between two marker comments, named after the environment when the
        project exposes several; the rest of the file is kept as is.

        Raises:
            click.ClickException: If the environment is unknown, the markers are
                missing or, with --check, if a block is stale.
        """
        from armature.deploy.platform import update_api_block
        from armature.kedro.config import project_path

        if exposure.environments:
            # Un bloc nommé par environnement : `--env` en choisit un
            if env is not None and env not in names:
                raise click.ClickException(f"Unknown environment {env!r}: expected one of {', '.join(names)}")
            targets = [(environment, marker) for environment, marker in exposure.targets if env in (None, environment)]
        else:
            # Un seul bloc sans nom : `--env` change l'environnement dont les paramètres sont lus
            targets = [(env or exposure.environment, None)]
        path = project_path() / exposure.fragment
        stale: List[str] = []
        for environment, marker in targets:
            with _project_context(environment) as (_, context):
                catalogs = exposure.catalogs(context.config_loader["parameters"])
            try:
                changed = update_api_block(path, catalogs, check=check, environment=marker)
            except (FileNotFoundError, ValueError) as error:
                raise click.ClickException(str(error)) from error
            if changed and check:
                stale.append(environment)
            elif not check:
                click.echo(f"{'Written' if changed else 'Up to date'} ({environment}): {exposure.fragment.as_posix()}")
        if stale:
            raise click.ClickException(
                f"{exposure.fragment.as_posix()}: exposure block stale for {', '.join(stale)} "
                f"(run `kedro {namespace} api-fragment`)"
            )
        if check:
            click.echo(f"Up to date: {exposure.fragment.as_posix()}")

    return api_fragment


# Fabrique du groupe de commandes d'un projet
def make_cli(
    namespace: str,
    *,
    expected_datasets: Optional[ExpectedDatasets] = None,
    extra_checks: Sequence[ConfigCheck] = (),
    lock: Optional[Any] = None,
    invalidation: Optional[Any] = None,
    api_exposure: Optional[Any] = None,
    extra_commands: Sequence[click.Command] = (),
) -> click.Group:
    """Build the command group of a project, loaded by Kedro from ``<package>.cli``.

    Args:
        namespace: Group of the commands (``kedro <namespace> …``).
        expected_datasets: Function deriving from the parameters what every
            catalog dataset must designate, compared by ``config-check``.
        extra_checks: Configuration checks of the project, run by
            ``config-check``: each receives the parameters and the
            configuration loader of the environment and returns one message
            per difference.
        lock: Methodological lock of the project
            (:class:`armature.methodology.MethodologyLock`); the ``methodology``
            command exists only when it is given.
        invalidation: Declarations of the invalidable steps
            (:class:`armature.kedro.invalidation.Invalidation`); the
            ``invalidate-freshness`` command exists only when they are given.
        api_exposure: Catalogs of the project exposed to the shared read
            API of a platform (:class:`armature.deploy.platform.ApiExposure`):
            adds ``api-fragment``.
        extra_commands: Commands of the project added to the group.

    Returns:
        The group holding the ``namespace`` group of commands.

    Examples:
        >>> cli = make_cli("example")
        >>> sorted(cli.commands["example"].commands)
        ['config-check', 'docs-config', 'render-argo', 'run']
    """

    @click.group(name="project")
    def cli() -> None:
        """Project commands."""

    @cli.group(name=namespace)
    def group() -> None:
        """Commands of the project."""

    group.add_command(_config_check_command(expected_datasets, extra_checks))
    group.add_command(run)
    group.add_command(_render_argo_command(namespace))
    group.add_command(_docs_config_command(namespace))
    if lock is not None:
        group.add_command(_methodology_command(lock))
    if invalidation is not None:
        group.add_command(_invalidate_command(invalidation))
    if api_exposure is not None:
        group.add_command(_api_fragment_command(namespace, api_exposure))
    for command in extra_commands:
        group.add_command(command)
    return cli
