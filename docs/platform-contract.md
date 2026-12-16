# Contrat plateforme

Cette page liste ce que le **backend** d'un projet construit sur `armature` attend du cluster et
des services qui l'entourent. Un dépôt plateforme qui fournit ces éléments peut déployer
n'importe quel projet `armature` sans connaître son code. Le contrat est vérifié à deux
moments :

- **avant le déploiement**, par `kedro <namespace> config-check` (catalogue et paramètres
  cohérents) et par le rendu du chart sans cluster (valeurs requises présentes) ;
- **au déploiement**, par le contrôle de **pré-vol** du chart (hook `PreSync` d'ArgoCD ou
  `helm test`) : variables attendues présentes, serveur MLflow joignable, identifiants
  PostgreSQL acceptés, préfixe S3 listable. Le pré-vol n'affiche jamais une valeur.

## Ce que le backend attend

| Besoin | Forme attendue | Valeur du chart backend |
|---|---|---|
| Catalogues DuckLake | une base PostgreSQL par catalogue, préfixée par le projet ; un Secret `<préfixe>-postgres-credentials` aux clés `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD`, `PGDATABASE`, `PGADMINUSER` | `postgres.existingSecret` (requis, sauf `ducklake.enabled: false`) |
| Stockage | un Secret `<préfixe>-s3-credentials` (point d'accès, clés, région) et un préfixe S3 propre au projet | `extraSecretEnvFrom`, `preflight.s3Path` |
| Suivi | un Secret `<préfixe>-mlflow-credentials` (`MLFLOW_TRACKING_URI` interne, identifiants) ; des expériences MLflow préfixées par le projet | `mlflow.existingSecret` ou `mlflow.url` |
| Exécution | un contrôleur Argo Workflows (namespacé ou non) de version au moins égale à celle déclarée ; le compte de service du projet | `argo.version` (requis), `serviceAccount.*` |
| Téléchargements (facultatif) | un Secret `<préfixe>-api-credentials` des clés d'API des fournisseurs de données | `extraSecretEnvFrom` ou `secretEnv` |
| Lecture par un frontend (facultatif) | un rôle PostgreSQL `<préfixe>_reader` en lecture seule sur les catalogues publiés | — (frontend) |

Les Secrets entiers nommés par `postgres.existingSecret`, `mlflow.existingSecret` et
`extraSecretEnvFrom` sont montés en variables d'environnement des pods (`envFrom`) ;
`secretEnv` monte une clé précise d'un Secret sous un nom de variable choisi. Le pré-vol exige
au moins `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD`, `MLFLOW_TRACKING_URI` et chaque variable de
`secretEnv`. Un projet sans DuckLake (`ducklake.enabled: false`) n'attend aucun PostgreSQL : les
variables `PG*` et ce contrôle disparaissent.

Le client S3 des registres de fraîcheur lit `AWS_S3_ENDPOINT`, `AWS_ACCESS_KEY_ID`,
`AWS_SECRET_ACCESS_KEY` et `AWS_SESSION_TOKEN`. Les quatre doivent exister : avec des clés
permanentes, le projet pose `AWS_SESSION_TOKEN` vide (`env` des valeurs du chart).

## Règles

**Préfixe obligatoire.** Tout nom porté par un projet sur une ressource partagée est préfixé par
le projet : `WorkflowTemplate` et `CronWorkflow` (`workflow.name`), mutex, Secrets, compte de
service, bases et rôles PostgreSQL, préfixes S3, expériences MLflow, labels
(`labelPrefix`). Plusieurs projets partagent ainsi un même namespace, un même PostgreSQL et un
même serveur MLflow sans collision.

**Aucun secret dans git.** Le chart ne crée aucun secret à partir d'une valeur versionnée et
n'en génère aucun au hasard (ArgoCD le régénérerait à chaque synchronisation). Les Secrets
viennent, par ordre de préférence :

1. d'un **opérateur** (par exemple CloudNativePG, qui crée un Secret par rôle géré) ;
2. d'un **gestionnaire de secrets externe** (External Secrets Operator alimenté par un coffre) :
   le dépôt plateforme versionne l'`ExternalSecret`, la valeur vit dans le coffre ;
3. en dernier recours, d'une **commande d'amorçage** documentée dans le dépôt plateforme
   (`kubectl create secret … --from-env-file`).

Le mode `secrets.create` du chart reste réservé aux installations hors plateforme, avec des
valeurs fournies à l'installation, jamais par un fichier versionné.

**Rendu sans cluster.** Le chart ne lit rien sur le cluster au rendu : version d'Argo et noms
des Secrets sont des valeurs explicites. La découverte par `lookup` (`discovery.enabled`) n'est
qu'un repli facultatif pour `helm install`, désactivé par défaut, car ArgoCD rend les charts par
`helm template`.

**Services sans état partagés, services avec état opérés.** MLflow et le contrôleur Argo
Workflows ne gardent aucun état propre (tout est dans PostgreSQL et S3) : un seul serveur de
chaque sert tous les projets. PostgreSQL, qui porte les métadonnées des catalogues DuckLake et
de MLflow, est de préférence géré par un opérateur (bascule, sauvegarde continue, restauration
à un instant donné, rotation des mots de passe).

## Ce que le contrat ne couvre pas

- le **frontend** : un projet qui en a un le déploie par son propre chart, ou s'appuie sur un
  frontend mutualisé de la plateforme ; il ne lit que le catalogue de service, avec le rôle
  `<préfixe>_reader` ;
- la **planification** : les cadences sont des points d'entrée déclarés par le projet
  (`CronWorkflow` rendus par son chart), pas un service de la plateforme ;
- les **modèles entraînés** : laissés au registre de modèles de MLflow.

## Voir aussi

- [Architecture : backend, frontend, plateforme](concepts/architecture.md)
- [Chart bibliothèque backend](concepts/library-chart.md)
- [Déployer par ArgoCD](guides/deploy-argocd.md)
- [Déployer sans ArgoCD (Helm)](guides/deploy-helm.md)
