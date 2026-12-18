# Choisir ses briques

Un projet n'installe d'`armature` que ce dont il se sert. Le **cœur** suffit à un pipeline qui lit
et écrit des fichiers ; DuckLake et le téléchargement par statflows sont deux **extras**. Aucune
abstraction ne les remplace : sans DuckLake, le projet range ses données comme il l'entend, et le
socle n'en sait rien.

## Cœur et extras

| Brique | Ce qu'elle apporte | Paquets installés |
|---|---|---|
| cœur | fraîcheur sur les empreintes et les marques amont, registres JSON (local ou S3), protocole de suivi et rapports de run, verrou méthodologique, commandes `kedro <namespace>`, rendu Argo, chart bibliothèque, contrôle de la déclaration à une plateforme, console | kedro, argo-kedro, pandas, boto3… |
| `ducklake` | [tables](../reference/ducklake.md) transactionnelles et leurs [curseurs](../concepts/cursors.md), [publication de service](../concepts/serving.md) (tables plates et datasets au contrat), [maintenance](../concepts/maintenance.md) | dt-ducklake-manager, duckdb, psycopg2, pytz |
| `downloads` | étape de téléchargement incrémental `run_download` et dataset `ClientFactoryDataset` ; **inclut `ducklake`**, où statflows écrit | statflows |
| `mlflow` | hook MLflow gardé : requis par `project_settings`, donc par tout projet Kedro | kedro-mlflow, kedro-datasets, mlflow, psutil |
| `reports` | figures des rapports de run HTML | plotly |
| `docs`, `viz` | site du projet, visualisation interactive locale | mkdocs-material, kedro-viz, ruamel.yaml |

Ce qui se sert d'un extra absent échoue en le nommant, à l'import (`armature.steps.downloads`) ou
à la première connexion (tables DuckLake) :

```text
ImportError: No module named 'dt_ducklake_manager': install armature with its 'ducklake' extra (armature[ducklake])
```

## Cas d'usage

| Projet | Extras | Question `storage` du template |
|---|---|---|
| Statistiques publiées dans des catalogues DuckLake, sources téléchargées par statflows | `mlflow,reports,ducklake,downloads` | `ducklake`, `downloads: true` |
| Prévision de séries déjà disponibles, historique des origines interrogé en SQL | `mlflow,reports,ducklake` | `ducklake` |
| Règles métier ou scoring appliqués à des fichiers, sans base de données | `mlflow,reports` | `none` |

**Prendre DuckLake** quand plusieurs tâches écrivent la même table, quand un frontend ou une API
lit les résultats, ou quand l'historique doit s'interroger en SQL. Il demande un PostgreSQL et une
maintenance, que le socle fournit.

**S'en passer** quand chaque unité de travail écrit son propre fichier et que personne n'interroge
les tables. Le stockage objet suffit alors. Ce qu'on perd : les transactions entre plusieurs
fichiers, les curseurs (une étape aval relit la table, puis la fraîcheur ne retient que les unités
dont la marque ou l'empreinte a changé), le catalogue de service et la maintenance.

## Déclarer les dépendances

Sans DuckLake :

```toml
[project]
dependencies = ["armature[mlflow,reports]"]

[tool.uv.sources]
armature = { git = "https://github.com/qbolliet/armature", tag = "v0.3.0" }
```

Avec DuckLake, une source de plus :

```toml
[project]
dependencies = ["armature[mlflow,reports,ducklake]"]

[tool.uv.sources]
armature = { git = "https://github.com/qbolliet/armature", tag = "v0.3.0" }
dt-ducklake-manager = { git = "https://github.com/qbolliet/dt-ducklake-manager", tag = "v0.7.1" }
```

Avec les téléchargements, `statflows` épingle lui-même une version git de `dt-ducklake-manager` :
la ligne `override-dependencies` fait prévaloir celle du projet.

```toml
[project]
dependencies = ["armature[mlflow,reports,ducklake,downloads]"]

[tool.uv]
override-dependencies = ["dt-ducklake-manager"]

[tool.uv.sources]
armature = { git = "https://github.com/qbolliet/armature", tag = "v0.3.0" }
statflows = { git = "https://github.com/qbolliet/statflows", tag = "v0.6.0" }
dt-ducklake-manager = { git = "https://github.com/qbolliet/dt-ducklake-manager", tag = "v0.7.1" }
```

## Ce qui change sans DuckLake

- **Catalogue Kedro.** Le registre de fraîcheur se déclare par son module du cœur,
  `armature.kedro.registry_dataset.FreshnessRegistryDataset`.
  `armature.kedro.datasets.FreshnessRegistryDataset` désigne la même classe, au milieu des
  datasets DuckLake.
- **Écriture des données.** Un nœud écrit ses données **avant** d'appeler `finish_step`, qui
  enregistre le registre : une écriture interrompue est alors recalculée, jamais oubliée. Un nœud
  qui renvoie un DataFrame à un dataset Kedro l'écrirait après le registre.
- **Catalogue et paramètres.** `config-check` compare tout dataset qui a une méthode
  `designation()`, y compris ceux du projet.
- **Chart.** La valeur `ducklake.enabled: false` lève l'exigence du Secret PostgreSQL et retire ce
  contrôle du pré-vol ([chart bibliothèque](../concepts/library-chart.md#sans-ducklake)).
- **Maintenance.** Le pipeline `maintenance` n'existe pas, donc aucun gestionnaire de fin ne
  referme les runs MLflow restés ouverts après l'arrêt brutal d'un pod.

Le template génère tout cela avec `storage: none`. Ses tables sont des fichiers Parquet, un par
série et par origine, écrits par un petit module du projet (`<paquet>/files.py`) que celui-ci
adapte ou remplace.

## Venir d'une version sans extras

Jusqu'à la version 0.2, DuckLake et statflows étaient toujours installés. Un projet existant ajoute
les extras dont il se sert et passe à `dt-ducklake-manager` 0.7.1 ; son code, son catalogue, ses
registres et son chart ne changent pas :

```toml
dependencies = ["armature[mlflow,reports,ducklake,downloads]"]
```

Python 3.13 est la seule version prise en charge : un projet dont `requires-python` admet la 3.14
le ramène à `>=3.13,<3.14`, sans quoi uv ne trouve pas de résolution.

## Voir aussi

- [Créer un projet](create-project.md)
- [Intégrer armature dans un projet Kedro](kedro-integration.md)
- [Autres familles de pipelines](pipeline-families.md)
