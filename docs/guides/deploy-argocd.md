# Déployer par ArgoCD

Dans le modèle GitOps, un dépôt décrit une **Application ArgoCD** par projet et par
environnement. Elle référence le chart backend publié et ses valeurs d'environnement. Déployer
une nouvelle version revient à changer une ligne de ce dépôt : version du chart, tag d'image.

Un dépôt plateforme qui suit le contrat de projet écrit lui-même cette Application à partir de
`deploy/platform/` ([Déclarer le projet dans un dépôt plateforme](declare-platform.md)). Cette
page sert à tout autre ArgoCD : l'Application s'écrit à la main, et le dossier
`deploy/platform/` du projet reste une liste de ce qu'il faut fournir (bases, rôles, secrets,
valeurs d'instance).

## Application type

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: example-pipeline-prod
  namespace: argocd
spec:
  project: default
  destination:
    server: https://kubernetes.default.svc
    namespace: example
  source:
    repoURL: ghcr.io/example-org/charts      # registre OCI, sans préfixe oci://
    chart: example-pipeline
    targetRevision: 0.3.0
    helm:
      releaseName: example-pipeline
      valuesObject:
        kedroEnv: cloud
        image: {repository: ghcr.io/example-org/example, tag: 0.3.0}
        argo: {version: "3.6"}
        postgres: {existingSecret: example-postgres-credentials}
        mlflow: {existingSecret: example-mlflow-credentials}
        extraSecretEnvFrom: [example-s3-credentials]
        # Bucket et point d'accès lus par la configuration du projet dans les pods
        env: {S3_BUCKET: example-bucket, AWS_S3_ENDPOINT: s3.example.org, AWS_DEFAULT_REGION: eu-west-3}
        preflight: {s3Path: "s3://example-bucket/example/"}
  syncPolicy:
    automated: {prune: true, selfHeal: true}
    syncOptions: [CreateNamespace=false]
```

## Points d'attention

- **`releaseName` explicite.** ArgoCD rend le chart par `helm template` avec, par défaut, le nom
  de l'Application comme nom de release. Le fixer garde des noms de ressources stables quand
  l'Application est renommée ou dupliquée par environnement.
- **Rendu sans cluster.** ArgoCD ne donne pas accès au cluster au rendu : `lookup` renvoie
  toujours vide. Les valeurs `argo.version` et `postgres.existingSecret` sont donc requises, et
  `discovery.enabled` reste faux.
- **Pré-vol en `PreSync`.** Le pod de contrôle porte à la fois `helm.sh/hook: test` et
  `argocd.argoproj.io/hook: PreSync`. ArgoCD le lance avant chaque synchronisation : une
  synchronisation dont les secrets ou les services sont absents échoue avant de modifier le
  `WorkflowTemplate`. Son `ConfigMap` passe en premier (`sync-wave: -1`).
- **Suivi des ressources.** Le suivi par annotation (`application.resourceTrackingMethod:
  annotation` dans `argocd-cm`) évite les conflits de label quand plusieurs Applications
  partagent un namespace.
- **Workflows exécutés.** Les objets `Workflow` créés par les `CronWorkflow` n'appartiennent pas
  au chart : ArgoCD ne les élague pas et ne les relance pas. Leur cycle de vie relève d'Argo
  Workflows (TTL, `podGC`, tentatives).
- **Secrets.** Le chart ne crée aucun Secret en mode GitOps (`secrets.create: false` par défaut).
  Ils viennent d'un opérateur ou d'un gestionnaire de secrets externe (voir le
  [contrat plateforme](../platform-contract.md)).

## Promotion d'une version

1. La release du projet publie l'image et le chart backend à la même version.
2. Une PR sur le dépôt plateforme change `targetRevision` et `image.tag`.
3. À la fusion, ArgoCD synchronise : pré-vol, puis `WorkflowTemplate`, `CronWorkflow`, compte de
   service.
4. Retour arrière : `git revert` de la PR.

## Voir aussi

- [Déclarer le projet dans un dépôt plateforme](declare-platform.md)
- [Déployer sans ArgoCD (Helm)](deploy-helm.md)
- [Chart bibliothèque backend](../concepts/library-chart.md)
- [Contrat plateforme](../platform-contract.md)
