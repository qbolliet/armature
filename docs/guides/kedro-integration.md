# Intégrer armature dans un projet Kedro

Ce guide part d'un projet Kedro existant (paquet `example`, groupe de commandes
`kedro example …`) et le branche sur `armature` : réglages, commandes, configuration, chart
backend et site de documentation. Les noms sont à remplacer par ceux du projet.

## 1. Dépendances

```toml
[project]
dependencies = ["armature[mlflow,ducklake]"]

[tool.uv.sources]
armature = { git = "https://github.com/qbolliet/armature", tag = "v0.3.0" }
dt-ducklake-manager = { git = "https://github.com/qbolliet/dt-ducklake-manager", tag = "v0.7.1" }

[tool.kedro]
package_name = "example"
project_name = "example"
kedro_init_version = "1.6.0"
```

L'extra `mlflow` est nécessaire : les réglages posent le hook MLflow gardé. `ducklake` sert aux
tables DuckLake, à la publication de service et à la maintenance, employées dans ce guide ; un
projet qui s'en passe le retire ([Choisir ses briques](choose-bricks.md)). Ajoutez `downloads` pour
les téléchargements statflows, `reports` pour les figures des rapports HTML et `docs` pour le site.

## 2. Réglages (`example/settings.py`)

```python
from armature.kedro.settings import project_settings

_SETTINGS = project_settings(
    "example",                         # résolveurs `example.env`, `example.test_root`, groupe CLI
    test_root_env="EXAMPLE_TEST_ROOT",  # racine temporaire de l'environnement `test`
    conf_source="conf",
)
CONF_SOURCE = _SETTINGS.conf_source
CONFIG_LOADER_CLASS = _SETTINGS.config_loader_class
CONFIG_LOADER_ARGS = _SETTINGS.config_loader_args
HOOKS = _SETTINGS.hooks
DISABLE_HOOKS_FOR_PLUGINS = _SETTINGS.disable_hooks_for_plugins
```

`project_settings` garantit les invariants du socle : fusion « soft » des paramètres (blocs
fusionnés récursivement, listes remplacées), motifs de configuration `argo` et `mlflow`, ordre
des hooks (`RunHooks` puis `GuardedMlflowHook`) et désactivation du hook natif de kedro-mlflow,
remplacé par sa version gardée qui ne fait jamais échouer un run.
Les filtres de périmètre du forçage ponctuel (`scope_filters=`) et des motifs de configuration
propres au projet (`extra_config_patterns=`) s'ajoutent au besoin.

## 3. Commandes (`example/cli.py`)

```python
from armature.ducklake import DuckLakeLocation
from armature.kedro.cli import make_cli, run  # noqa: F401  (commande `run` des pods)


def expected_datasets(parameters):
    """Ce que chaque dataset du catalogue doit désigner, déduit des paramètres."""
    return {"model.scores": DuckLakeLocation(**parameters["model"]["LOCATION"])}


cli = make_cli("example", expected_datasets=expected_datasets)
```

Le groupe `kedro example` reçoit `config-check`, `render-argo`, `docs-config`, et
`methodology` / `invalidate-freshness` quand le projet passe `lock=` / `invalidation=`.
`python -m example` (commande des pods) trouve la commande `run` dans `example.cli`.

## 4. Configuration

| Fichier | Rôle |
|---|---|
| `conf/base/parameters_<bloc>.yml` | une clé racine par fichier (`runtime`, `tracking`, `maintenance`, blocs des étapes) |
| `conf/base/catalog.yml` | datasets `armature.kedro.datasets.*` (tables DuckLake, registres de fraîcheur, catalogue de service) et `armature.kedro.mlflow_datasets.*` (métriques et artefacts par nœud) |
| `conf/base/credentials.yml` | identifiants lus par `oc.env` uniquement (jamais dans les paramètres) |
| `conf/base/mlflow.yml` | expérience et nom du run lus par `${example.env:…}` |
| `conf/base/argo.yml` | types de machines, points d'entrée (`workflow.entry_points`), chart du projet (`workflow.chart`) |
| `conf/test/` | environnement isolé : catalogues fichiers et magasin MLflow sous `${example.test_root:…}` |

Exemple de catalogue :

```yaml
ducklake.catalogs:
  type: armature.kedro.datasets.DuckLakeCatalogsDataset
  credentials: ducklake

model.scores:
  type: armature.kedro.datasets.DuckLakeTableDataset
  credentials: ducklake
  location: {dbname: models, catalog_alias: models, schema: scores,
             bucket: example-bucket, data_path: example/datasets/models/}

mlflow.metrics.{node}:
  type: armature.kedro.mlflow_datasets.MlflowRunMetricsDataset
  prefix: ""
```

`kedro example config-check --env cloud` compare le catalogue aux attentes du projet avant tout
déploiement.

## 5. Chart backend

Le chart backend du projet est **mince** : il dépend de la bibliothèque et contient des gabarits
d'une ligne (voir [chart bibliothèque](../concepts/library-chart.md)).

```yaml
# helm/example-pipeline/Chart.yaml
apiVersion: v2
name: example-pipeline
version: 0.1.0
appVersion: "0.1.0"
dependencies:
  - name: armature-pipeline
    version: 0.1.0
    repository: oci://ghcr.io/qbolliet/charts
```

Puis :

```bash
uv run kedro example render-argo --env cloud     # helm/example-pipeline/files/dag-cloud.yaml
uv run armature chart sync helm/example-pipeline # pré-vol et schéma de valeurs
helm dependency build helm/example-pipeline
helm template example helm/example-pipeline --set kedroEnv=cloud
```

Le chart d'exemple du dépôt `armature` (`helm/tests/example`) montre les gabarits et les valeurs
minimales.

## 6. Site de documentation

Le plugin mkdocs `armature` (extra `docs`) injecte à la construction les pages génériques du
projet, sans jamais les écrire dans `docs/` :

| Clé de `pages` | Page |
|---|---|
| `configuration` | référence des paramètres par environnement |
| `catalog` | datasets du catalogue (type, emplacement DuckLake, registre) |
| `schedules` | points d'entrée planifiés, tâches et graphe de chaque DAG rendu |
| `chart` | valeurs commentées du chart backend et préréglages `values-*.yaml` |
| `links` | liens du projet (suivi, Argo, frontend, dépôt) |
| `pipeline` | présentation et lien vers le rendu statique de kedro-viz |

Les pages prennent place dans la navigation à l'endroit du **marqueur** `"armature:"`, seul
(`- "armature:"`) ou en valeur d'un titre :

```yaml
# mkdocs.yml du projet
plugins:
  - search
  - armature:
      namespace: example
      configuration_page: armature/configuration.md
      links:
        Suivi MLflow: https://mlflow.example.org
        Dépôt: https://github.com/example-org/example
nav:
  - Accueil: index.md
  - Méthodologie: methodology.md
  - Référence du projet: "armature:"
```

Options : `pages` (sous-ensemble des clés ci-dessus, toutes par défaut), `generated_dir`
(dossier des pages générées, `armature`), `chart_dir` (`helm/<workflow.chart>` d'`argo.yml`
par défaut), `links`, `kedro_viz` et `kedro_viz_dir`. Sans marqueur, les pages sont construites
mais absentes d'une navigation explicite ; sans `nav`, mkdocs les range avec les autres pages.

`uv run armature docs build` construit le site (mode strict par défaut).

## 7. CI

Les workflows réutilisables d'`armature` couvrent tests, image, charts et site : voir
[CI réutilisable](reusable-workflows.md).

## Voir aussi

- [Ajouter une étape](add-step.md)
- [Ajouter une cadence](add-cadence.md)
- [Contrat plateforme](../platform-contract.md)
