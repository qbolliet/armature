"""Configuration of the DAG data rendering, read from ``argo.yml`` and the parameters.

The ``argo`` configuration section holds two parts: the one validated by
argo-kedro (namespace, image, machine types, runner) and the project's
``workflow`` block, restricted to what shapes the DAG (entry points with the
tag of the nodes they run and their default cron schedule, retries, strict
dependencies, Helm chart reading the rendered files and environments rendered
for it). Everything that belongs to the deployment (image tag, namespace,
service account, deadlines, parallelism, environment and secrets of the pods)
is a value of the project's Helm chart.

The entry points are free: their names, their tags and their schedules are
declared by the project, at any frequency (a cron expression each); the
rendering knows no particular cadence.

One value comes from the parameters instead, since the pipeline steps read it
too: the MLflow system metrics settings (``tracking.SYSTEM_METRICS``).
"""
# Importation des modules
from __future__ import annotations
# Modules de base
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Tuple

# Nombre de champs d'une expression cron (minute, heure, jour du mois, mois, jour de la semaine)
CRON_FIELDS = 5


# Fonction de validation d'une expression cron
def validate_schedule(schedule: Any) -> str:
    """Return a cron expression, after checking its shape.

    Only the shape is checked (five fields separated by spaces): the values
    are read by Argo, which refuses an invalid one when the CronWorkflow is
    applied.

    Args:
        schedule: Cron expression of an entry point.

    Returns:
        The expression, its fields separated by single spaces.

    Raises:
        ValueError: If the expression does not have five fields.

    Examples:
        >>> validate_schedule("0 1 * * *")
        '0 1 * * *'
        >>> validate_schedule("0 1 * *")
        Traceback (most recent call last):
        ...
        ValueError: Invalid cron schedule '0 1 * *': expected 5 fields (minute hour day month weekday)
    """
    fields = str(schedule if schedule is not None else "").split()
    if len(fields) != CRON_FIELDS:
        raise ValueError(
            f"Invalid cron schedule '{schedule}': expected {CRON_FIELDS} fields (minute hour day month weekday)"
        )
    return " ".join(fields)


# Ressources d'un type de machine
@dataclass(frozen=True)
class MachineSpec:
    """Resources of a machine type (one pod).

    Attributes:
        cpu: CPU count (requests = limits).
        mem: Memory in GiB (requests = limits, so that an out-of-memory kill is predictable).
        num_gpu: GPU count (kept for argo-kedro, not rendered).
        emph_storage: Ephemeral storage in GiB (kept for argo-kedro, not rendered).

    Examples:
        >>> MachineSpec(cpu=4, mem=32).mem
        32
    """

    cpu: int
    mem: int
    num_gpu: int = 0
    emph_storage: int = 10


# Réglages d'un point d'entrée
@dataclass(frozen=True)
class EntryPointSettings:
    """Settings of one scheduled entry point (a DAG template and its CronWorkflow).

    Attributes:
        name: Entry point name, declared by the project: DAG template name and
            suffix of the CronWorkflow name.
        tag: Tag of the Kedro nodes it runs, declared by the project.
        schedule: Cron expression of the default scheduled start, in the
            workflow timezone.

    Examples:
        >>> EntryPointSettings("nightly", "cadence.nightly", "30 1 * * *").schedule
        '30 1 * * *'
    """

    name: str
    tag: str
    schedule: str


# Configuration complète du rendu
@dataclass(frozen=True)
class RenderConfig:
    """Everything the DAG rendering needs, independent of the Kedro session.

    Attributes:
        env: Kedro environment the DAG is computed for (a fan-out of nodes may
            follow the parameters of this environment).
        machine_types: Machine types by name.
        default_machine_type: Machine type of a node without one.
        default_retries: Retries on infrastructure error of a task.
        node_retries: Retries by node name pattern (``fnmatch``), first match wins.
        strict_dependencies: Upstream nodes a node (by name pattern) requires to
            have succeeded; any other dependency tolerates an upstream failure.
        entry_points: Entry points, in rendering order.
        system_metrics_enabled: Whether MLflow logs the pod's system metrics.
        system_metrics_sampling_seconds: Sampling interval of the system metrics.

    Examples:
        >>> config = RenderConfig(env="cloud", machine_types={"small": MachineSpec(1, 2)},
        ...     default_machine_type="small")
        >>> config.default_retries
        1
    """

    env: str
    machine_types: Mapping[str, MachineSpec]
    default_machine_type: str
    default_retries: int = 1
    node_retries: Mapping[str, int] = field(default_factory=dict)
    strict_dependencies: Mapping[str, Tuple[str, ...]] = field(default_factory=dict)
    entry_points: Tuple[EntryPointSettings, ...] = ()
    system_metrics_enabled: bool = True
    system_metrics_sampling_seconds: int = 30

    # Construction depuis les sections de configuration
    @classmethod
    def from_sections(cls, argo: Mapping[str, Any], parameters: Mapping[str, Any], env: str) -> "RenderConfig":
        """Build the configuration from the ``argo`` section and the parameters.

        Args:
            argo: The ``argo`` configuration section (``argo.yml`` merged for ``env``).
            parameters: The project parameters (``tracking.SYSTEM_METRICS``).
            env: Kedro environment the DAG is computed for.

        Returns:
            The rendering configuration.

        Raises:
            KeyError: If a required key is missing (an entry point without
                ``tag`` or ``schedule`` included).
            ValueError: If the default machine type is not defined, or a
                schedule is not a cron expression.

        Examples:
            >>> argo = {"machine_types": {"small": {"cpu": 1, "mem": 2, "num_gpu": 0}},
            ...         "default_machine_type": "small",
            ...         "workflow": {"entry_points": {
            ...             "monthly": {"tag": "cadence.monthly", "schedule": "0 3 1 * *"}}}}
            >>> RenderConfig.from_sections(argo, {}, "cloud").entry_points[0].schedule
            '0 3 1 * *'
        """
        workflow = dict(argo.get("workflow") or {})
        machine_types = {
            name: MachineSpec(
                cpu=int(spec["cpu"]),
                mem=int(spec["mem"]),
                num_gpu=int(spec.get("num_gpu", 0)),
                emph_storage=int(spec.get("emph_storage", 10)),
            )
            for name, spec in argo["machine_types"].items()
        }
        default_machine_type = argo["default_machine_type"]
        # Vérification du type de machine par défaut
        if default_machine_type not in machine_types:
            raise ValueError(f"Default machine type '{default_machine_type}' is not defined")
        retries = dict(workflow.get("retries") or {})
        system_metrics = dict((parameters.get("tracking") or {}).get("SYSTEM_METRICS") or {})
        entry_points = tuple(
            EntryPointSettings(
                name=name,
                tag=str(spec["tag"]),
                schedule=validate_schedule(spec["schedule"]),
            )
            for name, spec in (workflow.get("entry_points") or {}).items()
        )
        return cls(
            env=env,
            machine_types=machine_types,
            default_machine_type=default_machine_type,
            default_retries=int(retries.get("default", cls.default_retries)),
            node_retries={str(k): int(v) for k, v in (retries.get("nodes") or {}).items()},
            strict_dependencies={
                str(pattern): tuple(str(node) for node in nodes)
                for pattern, nodes in (workflow.get("strict_dependencies") or {}).items()
            },
            entry_points=entry_points,
            system_metrics_enabled=bool(system_metrics.get("ENABLED", cls.system_metrics_enabled)),
            system_metrics_sampling_seconds=int(
                system_metrics.get("SAMPLING_SECONDS", cls.system_metrics_sampling_seconds)
            ),
        )


# Chargement de la configuration du rendu pour un environnement
def load_render_config(env: str, package: Optional[str] = None) -> RenderConfig:
    """Load the rendering configuration of a Kedro environment.

    Args:
        env: Kedro environment rendered.
        package: Project package (see :func:`armature.kedro.config.project_package`).

    Returns:
        The rendering configuration.

    Examples:
        >>> load_render_config("prod").env  # doctest: +SKIP
        'prod'
    """
    from armature.kedro.config import load_config_section, load_parameters

    return RenderConfig.from_sections(
        load_config_section("argo", env, package), load_parameters(env, package), env
    )


# Bloc `workflow` de la configuration Argo
def _workflow(env: Optional[str], package: Optional[str]) -> Mapping[str, Any]:
    """Return the ``workflow`` block of the Argo configuration of an environment."""
    from armature.kedro.config import load_config_section

    return load_config_section("argo", env, package).get("workflow") or {}


# Environnements rendus pour le chart
def chart_environments(env: Optional[str] = None, package: Optional[str] = None) -> Tuple[str, ...]:
    """Return the Kedro environments whose DAG is rendered for the Helm chart.

    Args:
        env: Kedro environment whose ``argo.yml`` is read (``base`` merged with it).
        package: Project package (see :func:`armature.kedro.config.project_package`).

    Returns:
        The environments listed in ``workflow.chart_environments``.

    Raises:
        KeyError: If ``workflow.chart_environments`` is missing or empty.

    Examples:
        >>> chart_environments()  # doctest: +SKIP
        ('prod',)
    """
    environments = _workflow(env, package).get("chart_environments")
    if not environments:
        raise KeyError("argo.yml: workflow.chart_environments lists no environment to render")
    return tuple(str(name) for name in environments)


# Chart Helm qui lit les fichiers rendus
def chart_name(env: Optional[str] = None, package: Optional[str] = None) -> str:
    """Return the name of the Helm chart reading the rendered DAG data files.

    The files are written in its ``files/`` folder (``helm/<chart>/files``)
    and their header names it.

    Args:
        env: Kedro environment whose ``argo.yml`` is read (``base`` merged with it).
        package: Project package (see :func:`armature.kedro.config.project_package`).

    Returns:
        The value of ``workflow.chart``.

    Raises:
        KeyError: If ``workflow.chart`` is missing or empty.

    Examples:
        >>> chart_name()  # doctest: +SKIP
        'example-pipeline'
    """
    chart = _workflow(env, package).get("chart")
    if not chart:
        raise KeyError("argo.yml: workflow.chart names no Helm chart")
    return str(chart)


__all__ = [
    "EntryPointSettings",
    "MachineSpec",
    "RenderConfig",
    "chart_environments",
    "chart_name",
    "load_render_config",
    "validate_schedule",
]
