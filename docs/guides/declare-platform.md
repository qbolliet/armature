# Déclarer le projet dans un dépôt plateforme

Le dossier `deploy/platform/` d'un projet généré décrit ce que son backend attend du cluster,
selon le [contrat plateforme](../platform-contract.md). C'est un **fragment à reporter** dans le
dépôt plateforme : aucun outil du projet ne l'applique.

| Fichier | Destination | Rôle |
|---|---|---|
| `application.yaml` | `apps/<projet>/application.yaml` | Application ArgoCD multi-sources : chart OCI du projet, valeurs du dépôt plateforme (`$values`), `releaseName` explicite |
| `values-cloud.yaml` | `apps/<projet>/values-cloud.yaml` | valeurs de l'environnement : `kedroEnv`, tag d'image, version d'Argo, Secrets, préfixe S3 du pré-vol |
| `databases.yaml` | `postgres/databases/<projet>.yaml` | une ressource `Database` CloudNativePG par catalogue DuckLake, préfixée |
| `roles.yaml` | fusionné dans `spec.managed.roles` du Cluster partagé | rôle d'écriture, rôle `<préfixe>_reader` si un frontend lit le service |
| `external-secrets.yaml` | `apps/<projet>/external-secrets.yaml` | `ExternalSecret` PostgreSQL, S3, MLflow (et clés d'API si téléchargements) |

Les chemins de destination sont indicatifs : le dépôt plateforme a sa propre organisation. Le
nom du cluster PostgreSQL (`shared-postgres`), du magasin de secrets (`platform-vault`) et
l'adresse du dépôt plateforme sont à adapter.

## Secrets attendus

| Secret | Clés | Valeur du chart |
|---|---|---|
| `<préfixe>-postgres-credentials` | `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD`, `PGDATABASE`, `PGADMINUSER` | `postgres.existingSecret` |
| `<préfixe>-s3-credentials` | `AWS_S3_ENDPOINT`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_DEFAULT_REGION` | `extraSecretEnvFrom` |
| `<préfixe>-mlflow-credentials` | `MLFLOW_TRACKING_URI`, identifiants | `mlflow.existingSecret` |
| `<préfixe>-api-credentials` (facultatif) | clés d'API des fournisseurs | `extraSecretEnvFrom` |

Aucune valeur n'est versionnée. Le contrôle de pré-vol du chart (hook `PreSync`) vérifie leur
présence avant chaque synchronisation, sans jamais les afficher.

## Vérifier avant la PR

Le smoke du template valide le fragment : rendu du chart avec `values-cloud.yaml`, puis
kubeconform sur le rendu, l'Application, les bases et les Secrets externes (schémas des CRD
épinglés). Dans le projet :

```bash
helm dependency build helm/<projet>-pipeline
helm template <projet> helm/<projet>-pipeline -f deploy/platform/values-cloud.yaml > rendered.yaml
CATALOG=https://raw.githubusercontent.com/datreeio/CRDs-catalog
kubeconform -strict -summary -schema-location default \
  -schema-location "$CATALOG/<commit Argo>/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json" \
  -schema-location "$CATALOG/<commit récent>/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json" \
  rendered.yaml deploy/platform/application.yaml deploy/platform/databases.yaml deploy/platform/external-secrets.yaml
```

kubeconform retient le premier schéma trouvé : le premier catalogue est épinglé sur un commit
dont les schémas Argo suivent la version du contrôleur déployé, le second, plus récent, fournit
les CRD absentes du premier (`Database` CloudNativePG, `ExternalSecret` v1). Le smoke du template
épingle les deux.

## Monter de version

1. Le tag `v<version>` du projet publie l'image et le chart backend à la même version.
2. Une PR du dépôt plateforme change `targetRevision` (`application.yaml`) et `image.tag`
   (`values-cloud.yaml`).
3. À la fusion, ArgoCD synchronise : pré-vol, puis `WorkflowTemplate` et `CronWorkflow`.
4. Retour arrière : `git revert` de la PR.

## Voir aussi

- [Contrat plateforme](../platform-contract.md)
- [Déployer par ArgoCD](deploy-argocd.md)
- [Créer un projet](create-project.md)
