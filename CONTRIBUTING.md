# Contributing

## Prerequisites

- [uv](https://docs.astral.sh/uv/) >= 0.5
- Python 3.13
- [Helm](https://helm.sh/) >= 3.8 and [kubeconform](https://github.com/yannh/kubeconform)
  for the chart checks (optional locally: the Helm tests are skipped without Helm; on
  Windows, `helm` inside WSL is found through `wsl -e helm`, or set `HELM_BIN`)

## Setting up the environment

```bash
uv sync --all-extras --group dev --group docs
```

## Useful commands

```bash
# Tests
uv run pytest                          # full suite, end-to-end tests included
uv run pytest -m "not slow"            # without the end-to-end tests (toy project, DuckLake)
uv run pytest -m "not ducklake and not downloads and not template"   # tests of the core

# Code quality
uv run ruff check .
uv run lint-imports                    # no project nor domain package, no extra in the core

# Helm library and example chart
helm lint helm/armature-pipeline
helm dependency build helm/tests/example
helm lint helm/tests/example
helm template example helm/tests/example --namespace example > rendered.yaml
kubeconform -strict -summary -schema-location default \
  -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' \
  rendered.yaml
uv run armature chart sync --check helm/tests/example

# Documentation (MkDocs)
uv run mkdocs serve                    # live preview on http://127.0.0.1:8000
uv run mkdocs build --strict           # fails on any warning

# Copier template (network, Helm and kubeconform required)
uv run pytest -m template              # generate, bootstrap and check one project per answer set
uv run pytest -m template -k files     # a single answer set (here, without DuckLake)
```

## Template and example

- `copier.yml` and `template/` hold everything a generated project modifies; what it must
  not modify stays in the package (library chart, generic site pages, commands).
- `examples/forecast-toy/` is the template rendered with its `.copier-answers.yml`, plus its
  bootstrap files (`uv.lock`, rendered DAG, chart copies, methodology lock).
  `tests/template/test_example_freshness.py` fails as soon as the template and the example
  differ. To regenerate it:

  ```bash
  UPDATE_EXAMPLE=1 uv run pytest tests/template/test_example_freshness.py
  cd examples/forecast-toy
  uv lock && uv run kedro forecast render-argo     && uv run armature chart sync helm/forecast-toy-pipeline     && uv run kedro forecast methodology check
  ```

- The smoke tests (`-m template`) write the generated projects under
  `build/template-smoke/<case>/` (ignored by git) and keep them for inspection.

## Language conventions

- **Code comments** (`#`): in **French**, in nominal form (`# Vérification des arguments`),
  explaining the *why*.
- **Docstrings**: in **English**, Google style (`Args`, `Returns`, `Raises`, `Examples`, with
  doctests when possible).
- **Documentation site**: in **French**, except the API reference generated from the
  docstrings.
- **README** and **CONTRIBUTING**: in **English**.
- No domain name: armature stays generic. Examples use neutral names (regions, items,
  editions, models, scores). Code, comments and docstrings never refer to a section of a
  design document: state the rule, its motivation and the expected values where they apply.

A new public module needs a `::: armature.module` entry in the matching page of
`docs/reference/` (the build is strict: an unknown module fails it).

## Tests

- No `__init__.py` at the root of `tests/`: pytest runs in *prepend* import mode, so test
  file basenames must be unique across folders, and shared helpers are imported with
  `from conftest import …`.
- End-to-end tests (toy Kedro project, temporary DuckLake catalogs) carry the `slow` marker.
- Tests that need an extra carry its marker, `ducklake` or `downloads`, and are skipped without
  it. The CI also runs the suite in an environment holding no extra at all; to reproduce it:

  ```bash
  UV_PROJECT_ENVIRONMENT=build/venv-core uv sync --frozen --no-default-groups --group dev
  UV_PROJECT_ENVIRONMENT=build/venv-core uv run --no-sync pytest \
    -m "not ducklake and not downloads and not template"
  ```

- Template smoke tests carry the `template` marker and are excluded by default
  (`addopts = -m "not template"`); `-m template` selects them.
- A golden file (`tests/**/golden/`) changes only with the code that renders it.

## Commit format (Conventional Commits)

```
<type>[(<scope>)]: <description>
```

| Type       | Description                          | Version impact |
|------------|--------------------------------------|----------------|
| `feat`     | New feature                          | minor          |
| `fix`      | Bug fix                              | patch          |
| `perf`     | Performance improvement              | patch          |
| `refactor` | Refactoring without behaviour change | —              |
| `test`     | Adding or changing tests             | —              |
| `docs`     | Documentation only                   | —              |
| `ci`       | Continuous integration               | —              |
| `build`    | Packaging, dependencies              | —              |
| `chore`    | Maintenance                          | —              |

A `!` after the type or `BREAKING CHANGE:` in the footer → `major` (while the version is
`0.x`, release-please bumps the minor version instead).

## Release workflow

Automated by [release-please](https://github.com/googleapis/release-please):

1. Conventional commits are merged into `main`.
2. release-please opens or updates a **release PR**: version in `pyproject.toml`, in the
   `Chart.yaml` of the library and of the example chart (`# x-release-please-version`
   markers), in the `armature` entry of both `uv.lock` files, and `CHANGELOG.md`.
3. Merging that PR creates the `vX.Y.Z` tag and the GitHub release.
4. The tag triggers the `charts` workflow, which publishes the library chart to
   `oci://ghcr.io/qbolliet/charts/armature-pipeline`.

The package, the library chart and the reusable workflows share one version: a project
upgrades them together.

Before publishing, the `charts` workflow checks that the chart version is the tag without its
`v`. A tag is never reused nor moved: publishing again means releasing a new version.

The `RELEASE_PLEASE_TOKEN` secret (a fine-grained personal access token with *contents* and
*pull requests* write access on this repository) is required: tags and pull requests created
with `GITHUB_TOKEN` trigger no workflow.
