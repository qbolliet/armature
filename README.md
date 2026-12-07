# armature

[![ci](https://github.com/qbolliet/armature/actions/workflows/ci.yml/badge.svg)](https://github.com/qbolliet/armature/actions/workflows/ci.yml)
[![charts](https://github.com/qbolliet/armature/actions/workflows/charts.yml/badge.svg)](https://github.com/qbolliet/armature/actions/workflows/charts.yml)
[![docs](https://github.com/qbolliet/armature/actions/workflows/docs.yml/badge.svg)](https://qbolliet.github.io/armature/)

**armature** is the production skeleton of the **backend** of a Kedro pipeline, whatever its
domain (statistics, machine learning, business rules). It gathers what every pipeline needs
once in production, so that a project keeps only its own steps, pipelines and configuration:

- **recompute only what changed**: freshness registries per unit of work, methodological
  fingerprints, DuckLake snapshot cursors, one-off forcing, methodology lock;
- **store and publish**: transactional DuckLake upserts, a serving catalog published in a
  single transaction for BI tools;
- **track without ever blocking**: MLflow runs per node and per unit, run reports with
  declarative checks and a health verdict;
- **schedule**: Argo Workflows DAG rendered from Kedro node tags, free cron entry points, a
  Helm **library chart** for the backend;
- **maintain**: daily DuckLake maintenance, PostgreSQL backups, orphan MLflow runs closed;
- **tooling**: `kedro <namespace> …` commands, reusable GitHub workflows, an mkdocs plugin for
  generated pages.

Documentation (in French): <https://qbolliet.github.io/armature/>

## Installation

armature is distributed through git tags. In the `pyproject.toml` of a uv-managed project:

```toml
[project]
dependencies = ["armature[mlflow]"]

[tool.uv]
override-dependencies = ["dt-ducklake-manager"]

[tool.uv.sources]
armature = { git = "https://github.com/qbolliet/armature", tag = "v0.1.0" }
statflows = { git = "https://github.com/qbolliet/statflows", tag = "v0.4.1" }
dt-ducklake-manager = { git = "https://github.com/qbolliet/dt-ducklake-manager", tag = "v0.6.1" }
```

uv only reads git sources from the root project, hence the repeated `statflows` and
`dt-ducklake-manager` sources.

| Extra | Contents | Needed for |
|---|---|---|
| `mlflow` | kedro-mlflow, kedro-datasets, mlflow, psutil | **any Kedro project**: `armature.kedro.settings` installs the guarded MLflow hook |
| `reports` | plotly | figures of the HTML run reports |
| `docs` | mkdocs-material, kedro-viz, ruamel.yaml | the project's documentation site (`armature` mkdocs plugin) |
| `viz` | kedro-viz | local interactive visualisation |

The core (DuckLake access, freshness, serving, steps, tracking protocol, methodology lock,
Argo rendering, `armature` console) imports without any extra.

The Helm library chart is published as an OCI artifact, at the same version as the package:

```yaml
dependencies:
  - name: armature-pipeline
    version: 0.1.0
    repository: oci://ghcr.io/qbolliet/charts
```

## Quick start

```python
# example/settings.py
from armature.kedro.settings import project_settings

_SETTINGS = project_settings("example", test_root_env="EXAMPLE_TEST_ROOT")
CONF_SOURCE = _SETTINGS.conf_source
CONFIG_LOADER_CLASS = _SETTINGS.config_loader_class
CONFIG_LOADER_ARGS = _SETTINGS.config_loader_args
HOOKS = _SETTINGS.hooks
DISABLE_HOOKS_FOR_PLUGINS = _SETTINGS.disable_hooks_for_plugins
```

```python
# example/cli.py
from armature.kedro.cli import make_cli, run  # noqa: F401

cli = make_cli("example")  # kedro example config-check | render-argo | docs-config
```

```bash
uv run kedro example render-argo --env cloud          # helm/<chart>/files/dag-cloud.yaml
uv run armature chart sync helm/example-pipeline      # preflight script + values schema
```

See the integration guide of the documentation for the catalog, the chart and the site.

## Reusable GitHub workflows

Projects call the workflows of this repository, pinned on a tag. The called workflows declare
no permissions: the caller grants them (a called workflow may only restrict them).

```yaml
permissions:
  contents: read

jobs:
  tests:
    uses: qbolliet/armature/.github/workflows/reusable-tests.yml@v0.1.0
    with:
      uv-args: --group dev --extra mlflow
      kedro-namespace: example
      chart-sync: helm/example-pipeline
    secrets: inherit

  charts:
    permissions:
      contents: read
      packages: write          # only to publish
    uses: qbolliet/armature/.github/workflows/reusable-helm.yml@v0.1.0
    with:
      charts: helm/example-pipeline
      presets: '[{"name": "cloud", "chart": "helm/example-pipeline", "set": ["kedroEnv=cloud"]}]'
      publish: ${{ startsWith(github.ref, 'refs/tags/v') }}
      oci-repository: oci://ghcr.io/example-org/charts
    secrets: inherit
```

| Workflow | Caller permissions |
|---|---|
| `reusable-tests.yml` | `contents: read` |
| `reusable-helm.yml` | `contents: read`, plus `packages: write` to publish |
| `reusable-image.yml` | `contents: read`, `packages: write` |
| `reusable-docs.yml` | `contents: read`, `pages: write`, `id-token: write` |

## Compatibility

| armature | Python | Kedro | statflows | Argo Workflows | Helm |
|---|---|---|---|---|---|
| 0.1.x | 3.13, 3.14 | 1.6+ | 0.4.1 | 3.x, declared by `argo.version` | 3.8+ (OCI) |

## Repository layout

| Path | Contents |
|---|---|
| `armature/` | the Python package |
| `helm/armature-pipeline/` | the Helm library chart |
| `helm/tests/example/` | an example backend chart, rendered and validated by CI |
| `tests/` | the test suite, including a toy Kedro project |
| `docs/` | the documentation site (French) |
| `.github/workflows/` | reusable workflows and the repository's own CI |

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
