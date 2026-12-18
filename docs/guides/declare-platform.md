# Déclarer le projet dans un dépôt plateforme

Un dépôt plateforme décrit, pour ArgoCD, ce qui tourne dans un ou plusieurs namespaces : les
services partagés (PostgreSQL, MLflow, Argo Workflows, éventuellement une API de lecture) et les
projets activés. Chaque instance y a son fichier, seul à porter ses valeurs (namespace, domaine,
bucket, registres, adresses des services).

Un projet s'y déclare par un dossier, `deploy/platform/` dans son propre dépôt, **copié sans
modification** dans `projects/<projet>/` du dépôt plateforme. Ce dossier dit ce que le projet est
et ce dont il a besoin, jamais où il est déployé. Il suit le **contrat de projet**, versionné
(`contractVersion: 1`), dont le schéma est livré avec `armature`.

`armature` n'impose pas de dépôt plateforme : le même chart s'installe aussi par une autre
Application ArgoCD ou par Helm ([Déployer par ArgoCD](deploy-argocd.md),
[Déployer sans ArgoCD](deploy-helm.md)).

## Contenu du dossier

| Fichier | Contenu |
|---|---|
| `project.yaml` | composants (un chart publié chacun), environnements, bases et rôles PostgreSQL, secrets attendus, exposition facultative à l'API |
| `values/*.yaml` | fichiers de valeurs Helm cités par `project.yaml` : ce qui ne dépend que du projet et de l'environnement |

Un projet généré par le template a un composant `pipeline` (son chart backend) et un
environnement `cloud` :

```yaml
contractVersion: 1
name: example-pipeline
components:
  pipeline:
    chart: {name: example-pipeline-pipeline, version: 0.1.0}
    requires: [postgresql, mlflow, argo-workflows]
    instanceValues:
      image:
        repository: "${registries.images.default}/example-pipeline"
        tag: "${image.tag}"
      argo:
        version: "${services.argo-workflows.version}"
      env:
        S3_BUCKET: "${s3.bucket}"
        AWS_S3_ENDPOINT: "${s3.endpoint}"
        AWS_DEFAULT_REGION: "${s3.region}"
      preflight:
        s3Path: "s3://${s3.bucket}/example-pipeline/"
environments:
  cloud:
    components:
      pipeline: {release: example-pipeline, valueFiles: [values/cloud.yaml]}
    databases:
      - {name: example_pipeline_series, owner: example_pipeline_writer}
      - {name: example_pipeline_forecasts, owner: example_pipeline_writer}
      - {name: example_pipeline_serving, owner: example_pipeline_writer}
roles:
  - {name: example_pipeline_writer, access: owner, connectionLimit: 20, passwordSecret: example-pipeline-writer-password}
secrets:
  - {name: example-pipeline-postgres-credentials, keys: [PGHOST, PGPORT, PGUSER, PGPASSWORD, PGDATABASE, PGADMINUSER]}
  - {name: example-pipeline-s3-credentials, keys: [AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY]}
  - {name: example-pipeline-mlflow-credentials, keys: [MLFLOW_TRACKING_URI, MLFLOW_TRACKING_USERNAME, MLFLOW_TRACKING_PASSWORD]}
```

Sans DuckLake, ni bases, ni rôles, ni secret PostgreSQL. Avec un frontend lecteur
(`serving_reader`) ou l'exposition à l'API (`api_exposure`), un rôle `<préfixe>_reader` en
lecture seule s'ajoute.

## Valeurs d'instance

Ce qui varie d'une instance à l'autre s'écrit dans `instanceValues`, aux noms des valeurs du
chart, avec des variables de la liste fermée du contrat : `${registries.images.<nom>}`,
`${image.tag}`, `${s3.bucket}`, `${s3.endpoint}`, `${s3.region}`, `${namespace}`, `${domain}`,
`${host}`, `${ingress.className}`, `${project}`, `${environment}`,
`${services.<service>.<champ>}`. La plateforme les remplace au rendu, dans `instanceValues` et
`api` seulement ; une variable inconnue arrête le rendu.

Le bucket et le point d'accès S3 arrivent ainsi dans les pods (`S3_BUCKET`, `AWS_S3_ENDPOINT`),
où la configuration du projet les lit par le résolveur `<namespace>.env`. L'image ne contient
aucune valeur d'instance : elle se déploie telle quelle sur toute instance, et changer de bucket
ou de namespace ne recalcule aucune unité (ni l'un ni l'autre n'entre dans une empreinte).
Changer le bucket d'un catalogue DuckLake existant demande en revanche de migrer ses données :
le catalogue garde l'emplacement de ses fichiers et refuse d'être rattaché à un autre.

## Contrôler le dossier

```bash
uv run armature platform check            # deploy/platform par défaut
```

La commande applique le schéma de la version du contrat déclarée, puis les règles que la
plateforme ne vérifie qu'au rendu : variables de la liste fermée et seulement là où elles sont
remplacées, fichiers de valeurs présents et cités, bases possédées par un rôle `owner` déclaré,
catalogues exposés sur des bases déclarées et lus avec le secret d'un rôle `read`, releases,
noms d'hôte et bases uniques. La CI du projet la lance (entrée `platform-fragment` du workflow
réutilisable).

## Activer le projet dans le dépôt plateforme

1. Copier `deploy/platform/` dans `projects/<projet>/` du dépôt plateforme, sans retouche.
2. Dans le fichier d'instance, activer l'environnement avec une étiquette d'image immuable :
   `projects.<projet>.environments.cloud.imageTag: 1.2.3` (ou `sha-…`).
3. Créer les secrets attendus selon la procédure du dépôt plateforme : `project.yaml` en donne
   les noms et les clés, jamais les valeurs. Les secrets des rôles (`passwordSecret`) sont tenus
   par l'opérateur PostgreSQL quand la plateforme le gère.
4. La CI du dépôt plateforme rend l'instance sans cluster et valide le résultat ; à la fusion,
   ArgoCD synchronise : pré-vol, puis `WorkflowTemplate` et `CronWorkflow`.

Une source dont le fournisseur exige une clé d'API ajoute son secret à `extraSecretEnvFrom`
dans les valeurs du chart et à `secrets` dans `project.yaml`.

## Monter de version

1. L'étiquette `v<version>` du projet publie l'image et le chart backend à la même version.
2. Le projet recopie son dossier `deploy/platform/` si celui-ci a changé (nouvelle version de
   chart dans `components.pipeline.chart.version`, nouveau secret…).
3. Une PR du dépôt plateforme change `imageTag` dans le fichier d'instance. Retour arrière :
   `git revert` de la PR.

## Exemple réel

[trade-analysis](https://github.com/qbolliet/trade-analysis) déclare ainsi son pipeline et son
tableau de bord, chacun composant de son propre chart.

## Voir aussi

- [Contrat plateforme](../platform-contract.md)
- [Exposer ses résultats](expose-results.md)
- [Déployer par ArgoCD](deploy-argocd.md)
- [Créer un projet](create-project.md)
