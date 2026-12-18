# Déclaration de forecast-toy à un dépôt plateforme

Ce dossier déclare le backend à un dépôt plateforme réconcilié par ArgoCD. Il se copie **sans
modification** dans `projects/forecast-toy/` de ce dépôt, puis le projet s'active dans le
fichier d'instance (`projects.forecast-toy.environments.cloud.imageTag`).

| Fichier | Contenu |
|---|---|
| `project.yaml` | composant `pipeline` (chart `forecast-toy-pipeline`), environnement `cloud`, bases, rôles et secrets attendus |
| `values/cloud.yaml` | valeurs de l'environnement, identiques sur toute instance |

Aucune valeur d'instance n'y figure : image, version d'Argo, bucket, point d'accès et région S3
arrivent par les variables `${…}` des `instanceValues`, que la plateforme remplace. Contrôle,
aussi lancé par la CI du projet :

```bash
uv run armature platform check
```

## Exposition à l'API de lecture

Le bloc `api` de l'environnement `cloud` expose le catalogue de service `forecast_toy_serving`
à l'API de lecture de la plateforme, qui s'y connecte avec le rôle `forecast_toy_reader`
(secret `forecast-toy-reader-password`, clés `username` et `password`). Il se régénère
depuis les paramètres de service (`serving.DATASETS`), et la CI vérifie qu'il est à jour :

```bash
uv run kedro forecast api-fragment
```

## Secrets attendus

| Secret | Clés | Valeur du chart |
|---|---|---|
| `forecast-toy-postgres-credentials` | `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD`, `PGDATABASE`, `PGADMINUSER` | `postgres.existingSecret` |
| `forecast-toy-s3-credentials` | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | `extraSecretEnvFrom` |
| `forecast-toy-mlflow-credentials` | `MLFLOW_TRACKING_URI`, `MLFLOW_TRACKING_USERNAME`, `MLFLOW_TRACKING_PASSWORD` | `mlflow.existingSecret` |
| `forecast-toy-writer-password`, `forecast-toy-reader-password` | `username`, `password` | mots de passe des rôles, tenus par l'opérateur PostgreSQL |

Le contrôle de pré-vol du chart (hook `PreSync`) vérifie leur présence avant chaque
synchronisation, sans jamais afficher une valeur.

## Ressources partagées, toutes préfixées par `forecast-toy`

- release `forecast-toy`, compte de service `forecast-toy-workflow` ;
- bases `forecast_toy_series`, `forecast_toy_forecasts`, `forecast_toy_serving` et rôle
  `forecast_toy_writer`, rôle de lecture `forecast_toy_reader` ;
- préfixe `forecast-toy/` du bucket de l'instance ;
- expériences MLflow `forecast-toy-*` ;
- WorkflowTemplate `forecast-toy` et CronWorkflow `forecast-toy-<cadence>`.

Changer le bucket d'un catalogue DuckLake existant demande de migrer ses données : le catalogue
garde l'emplacement de ses fichiers et refuse d'être rattaché à un autre (le run échoue).

## Promotion d'une version

1. L'étiquette `v<version>` du projet publie l'image et le chart à la même version.
2. Une PR du dépôt plateforme change `imageTag` dans le fichier d'instance et, si le chart a
   changé, la version du composant (`chart.version` ici, ou `versions` dans l'instance).
3. ArgoCD synchronise : pré-vol, puis WorkflowTemplate et CronWorkflow. Retour arrière : `git
   revert` de la PR.
