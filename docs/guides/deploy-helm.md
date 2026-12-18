# Déployer sans ArgoCD (Helm)

Le chart backend s'installe aussi directement par Helm, sans ArgoCD ni dépôt plateforme. C'est
utile pour un essai, un environnement de développement ou un cluster sans ArgoCD. Le dossier
`deploy/platform/` du projet sert alors de liste de ce qu'il faut fournir : bases et rôles
PostgreSQL, secrets, valeurs d'instance.

## Installation

```bash
helm upgrade --install example-pipeline oci://ghcr.io/example-org/charts/example-pipeline \
  --version 0.3.0 --namespace example \
  --set kedroEnv=cloud \
  --set image.tag=0.3.0 \
  --set argo.version=3.6 \
  --set postgres.existingSecret=example-postgres-credentials \
  --set mlflow.existingSecret=example-mlflow-credentials \
  --set env.S3_BUCKET=example-bucket \
  --set env.AWS_S3_ENDPOINT=s3.example.org \
  --set preflight.s3Path=s3://example-bucket/example/
helm test example-pipeline --namespace example     # contrôle de pré-vol
```

Le bucket et le point d'accès S3 ont pour défaut les réponses du template (`values.yaml` du
chart) : les variables `env.S3_BUCKET` et `env.AWS_S3_ENDPOINT` les remplacent pour une autre
instance, sans reconstruire l'image.

`helm test` lance le pod de pré-vol : il vérifie, sans afficher de valeur, les variables
attendues, la santé du serveur MLflow, les identifiants PostgreSQL et l'accès au préfixe S3. Le
code de sortie est le nombre de contrôles en échec.

## Découverte sur le cluster

Hors ArgoCD, Helm a accès au cluster au rendu. Avec `discovery.enabled: true`, le chart peut
déduire la version du contrôleur Argo et les Secrets PostgreSQL ou MLflow d'un service déjà
présent dans le namespace (par `lookup`). Les valeurs explicites restent prioritaires. Ce mode
n'est qu'un repli : ArgoCD et `helm template` ne voient pas le cluster.

## Secrets créés par le chart

Sans opérateur ni gestionnaire de secrets, `secrets.create: true` crée les Secrets à partir de
`secrets.data`. Les valeurs doivent être fournies à l'installation (`--set-file`, fichier de
valeurs non versionné), jamais par un fichier du dépôt :

```bash
helm upgrade --install example-pipeline ... \
  --set secrets.create=true \
  -f ~/secrets/example-values.yaml
```

## Rendu local

```bash
helm dependency build helm/example-pipeline
helm template example helm/example-pipeline --namespace example --set kedroEnv=cloud > rendered.yaml
kubeconform -strict -summary \
  -schema-location default \
  -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' \
  rendered.yaml
```

C'est ce que fait le workflow réutilisable des charts en CI.

## Voir aussi

- [Déployer par ArgoCD](deploy-argocd.md)
- [Chart bibliothèque backend](../concepts/library-chart.md)
- [CI réutilisable](reusable-workflows.md)
