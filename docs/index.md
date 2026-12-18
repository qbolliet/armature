# armature

`armature` est le **squelette de mise en production du backend** d'un pipeline Kedro, quel que
soit son domaine : statistique, apprentissage automatique ou règles métier. Il réunit ce dont
tout pipeline a besoin une fois en production, et qu'il serait coûteux de réécrire, puis de
maintenir, projet par projet :

- **ne recalculer que ce qui a changé** : registres de fraîcheur par unité de travail,
  empreintes méthodologiques, curseurs de snapshots DuckLake, forçage ponctuel ;
- **stocker et publier** (facultatif) : tables DuckLake (upsert transactionnel), catalogue de
  service publié en une transaction pour les outils de restitution ;
- **suivre sans jamais bloquer** : runs MLflow par nœud et par unité, rapport de run avec
  contrôles déclaratifs et verdict ;
- **ordonnancer** : DAG Argo Workflows rendu depuis les tags des nœuds Kedro, points d'entrée à
  cron libre, chart Helm **bibliothèque** pour le backend ;
- **entretenir** : maintenance DuckLake quotidienne, sauvegarde PostgreSQL, fermeture des runs
  orphelins ;
- **outiller** : commandes `kedro <namespace> …`, workflows GitHub réutilisables, plugin mkdocs
  des pages générées.

Le code générique vit dans le **paquet** : un projet le met à jour en changeant un tag. Le
projet ne garde que ce qui lui est propre : étapes, pipelines, configuration, chart backend
mince, éventuel frontend.

```mermaid
flowchart LR
  P[Projet Kedro<br/>étapes, pipelines, configuration] -->|importe| A[armature<br/>socle backend]
  P -->|importe| M[paquets de méthodologie<br/>du domaine]
  A -. extras .-> S[dt-ducklake-manager, statflows<br/>stockage DuckLake, acquisition]
  P -->|publie| C[image + chart backend]
  PF[dépôt plateforme<br/>ArgoCD] -. déploie .-> C
```

## Par où commencer

- **Comprendre** : [l'architecture en trois couches](concepts/architecture.md) (backend,
  frontend, plateforme), puis les concepts du backend, en commençant par la
  [fraîcheur](concepts/freshness.md).
- **Construire** : [choisir ses briques](guides/choose-bricks.md), [intégrer armature dans un
  projet Kedro](guides/kedro-integration.md), puis [ajouter une étape](guides/add-step.md) et [une
  cadence](guides/add-cadence.md).
- **Déployer** : le [contrat plateforme](platform-contract.md) liste ce que le backend attend du
  cluster ; [déclarer le projet dans un dépôt plateforme](guides/declare-platform.md),
  [déployer par un autre ArgoCD](guides/deploy-argocd.md) ou
  [sans ArgoCD, avec Helm](guides/deploy-helm.md).
- **Exposer** : [exposer ses résultats](guides/expose-results.md) à une API ou à un outil BI,
  [ajouter un frontend](guides/add-frontend.md).
- **Automatiser** : les [workflows GitHub réutilisables](guides/reusable-workflows.md).

## Installation

`armature` est publié par tags git. Dans le `pyproject.toml` d'un projet géré par uv :

```toml
[project]
dependencies = ["armature[mlflow,ducklake]"]

[tool.uv.sources]
armature = { git = "https://github.com/qbolliet/armature", tag = "v0.3.0" }
dt-ducklake-manager = { git = "https://github.com/qbolliet/dt-ducklake-manager", tag = "v0.7.1" }
```

La source de `dt-ducklake-manager` est répétée dans le projet : uv ne lit les sources git que du
projet racine. Un projet qui range ses données dans des fichiers la retire, avec l'extra
`ducklake` : voir [Choisir ses briques](guides/choose-bricks.md).

| Extra | Contenu | Quand l'installer |
|---|---|---|
| `ducklake` | dt-ducklake-manager, duckdb, psycopg2, pytz | tables DuckLake et curseurs, publication de service, maintenance |
| `downloads` | statflows (inclut `ducklake`) | téléchargement incrémental de sources dans des tables DuckLake |
| `mlflow` | kedro-mlflow, kedro-datasets, mlflow, psutil | tout projet Kedro : les réglages construits par `project_settings` posent le hook MLflow |
| `reports` | plotly | figures des rapports de run HTML |
| `docs` | mkdocs-material, kedro-viz, ruamel.yaml | site de documentation du projet (plugin `armature`) |
| `viz` | kedro-viz | visualisation interactive locale |

Le chart bibliothèque est publié en OCI : `oci://ghcr.io/qbolliet/charts/armature-pipeline`,
à la même version que le paquet.
