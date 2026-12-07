# Déclaration de forecast-toy dans le dépôt plateforme

Ce dossier est un **fragment à reporter** dans le dépôt plateforme : il n'est appliqué par
aucun outil du projet. Il décrit ce que le backend attend du cluster, selon le contrat
plateforme d'armature.

| Fichier | Destination dans le dépôt plateforme | Rôle |
|---|---|---|
| `application.yaml` | `apps/forecast-toy/application.yaml` | Application ArgoCD : chart backend OCI, `releaseName` explicite, valeurs `$values` |
| `values-cloud.yaml` | `apps/forecast-toy/values-cloud.yaml` | valeurs de l'environnement : tag d'image, version d'Argo, Secrets, préfixe S3 |
| `databases.yaml` | `postgres/databases/forecast-toy.yaml` | une base CloudNativePG par catalogue DuckLake |
| `roles.yaml` | fusionné dans `spec.managed.roles` du Cluster partagé | rôle d'écriture, rôle de lecture du frontend |
| `external-secrets.yaml` | `apps/forecast-toy/external-secrets.yaml` | Secrets alimentés par le coffre |

## Secrets attendus

| Secret | Clés | Valeur du chart |
|---|---|---|
| `forecast-toy-postgres-credentials` | `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD`, `PGDATABASE`, `PGADMINUSER` | `postgres.existingSecret` |
| `forecast-toy-s3-credentials` | `AWS_S3_ENDPOINT`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_DEFAULT_REGION` | `extraSecretEnvFrom` |
| `forecast-toy-mlflow-credentials` | `MLFLOW_TRACKING_URI`, `MLFLOW_TRACKING_USERNAME`, `MLFLOW_TRACKING_PASSWORD` | `mlflow.existingSecret` |

Aucune valeur n'est versionnée : le contrôle de pré-vol du chart (hook `PreSync`) vérifie leur
présence avant chaque synchronisation, sans jamais les afficher.

## Ressources partagées, toutes préfixées par `forecast-toy`

- namespace `forecast-toy`, compte de service `forecast-toy-workflow` ;
- bases `forecast_toy_series`, `forecast_toy_forecasts`, `forecast_toy_serving`, rôle
  `forecast_toy_writer` et `forecast_toy_reader` (lecture du
  catalogue de service par le frontend) ;
- préfixe `s3://example-bucket/forecast-toy/` ;
- expériences MLflow `forecast-toy-*` ;
- WorkflowTemplate `forecast-toy` et CronWorkflow `forecast-toy-<cadence>`.

## Promotion d'une version

1. Le tag `v<version>` du projet publie l'image et le chart à la même version.
2. Une PR du dépôt plateforme change `targetRevision` (`application.yaml`) et `image.tag`
   (`values-cloud.yaml`).
3. À la fusion, ArgoCD synchronise : pré-vol, puis WorkflowTemplate et CronWorkflow.
4. Retour arrière : `git revert` de la PR.
