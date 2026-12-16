# Chart bibliothèque `armature-pipeline`

Le déploiement du backend d'un projet est porté par un chart Helm **bibliothèque**
(`type: library`), `armature-pipeline`. Il ne s'installe pas seul : le chart du projet le
déclare en dépendance et appelle ses templates nommés. Le projet n'écrit ainsi que ses
valeurs et cinq gabarits d'une ligne, au lieu de recopier des centaines de lignes de
manifestes.

## Templates nommés

| Template | Ressources produites |
|---|---|
| `armature-pipeline.workflowtemplate` | le `WorkflowTemplate` (un DAG par point d'entrée) |
| `armature-pipeline.cronworkflows` | un `CronWorkflow` par point d'entrée |
| `armature-pipeline.serviceaccount` | compte de service, `Role` et `RoleBinding` (si `serviceAccount.create`) |
| `armature-pipeline.secrets` | secrets facultatifs (si `secrets.create`) |
| `armature-pipeline.preflight` | `ConfigMap` et `Pod` du contrôle de pré-vol |

Chaque gabarit du projet est une ligne. Les deux templates qui dépendent du DAG reçoivent
son texte, lu dans les fichiers du chart du projet :

```yaml
{{- include "armature-pipeline.workflowtemplate" (dict "root" $ "values" .Values "dag" (.Files.Get (printf "files/dag-%s.yaml" .Values.kedroEnv))) }}
```

```yaml
{{- include "armature-pipeline.serviceaccount" (dict "root" $ "values" .Values) }}
```

Pourquoi ce dictionnaire `(dict "root" $ "values" .Values "dag" …)` ? Un chart
bibliothèque est évalué dans le contexte du chart qui l'inclut, mais `.Files` n'y voit
que les fichiers de ce dernier : c'est donc le chart du projet qui lit les DAG rendus
(voir [Rendu Argo](argo-rendering.md)) et les passe en paramètre. `root` donne la
release, le nom et la version du chart ; `values` ses valeurs.

## Valeurs

Les valeurs sont complétées par des **défauts neutres** (aucun nom de projet, aucun
service ni secret présumé). Quelques valeurs n'ont volontairement pas de défaut et sont
requises ; leur absence fait échouer le rendu avec un message explicite :

| Valeur | Rôle |
|---|---|
| `workflow.name` | nom du `WorkflowTemplate`, préfixe des `CronWorkflow` |
| `workflow.command` | commande des pods, par exemple `["python", "-m", "example"]` |
| `image.repository` | dépôt de l'image du pipeline (`image.tag` : sinon `appVersion` du chart) |
| `serviceAccount.name` | compte de service des pods (créé si `serviceAccount.create`) |
| `kedroEnv` | environnement Kedro des pods ; choisit `files/dag-<kedroEnv>.yaml` |
| `labelPrefix` | préfixe des labels et annotations du projet |
| `argo.version` | version du contrôleur Argo (choisit `schedules` ou `schedule`, avant Argo 3.6) |
| `postgres.existingSecret` | secret des identifiants PostgreSQL des catalogues DuckLake (sans objet si `ducklake.enabled` est faux) |

Le reste est réglable : `schedules.*` (fuseau, `suspend`, politique de concurrence,
surcharge par point d'entrée : `schedules.entryPoints.<nom>.cron`, `suspend`, délais),
`workflow.*` (parallélisme, TTL, `runMutex` pour exclure deux points d'entrée entre eux,
paramètres), `env`, `secretEnv`, `mlflow.*`, `preflight.*`.

## Sans DuckLake

Un projet qui n'a pas de catalogue DuckLake le déclare dans ses valeurs :

```yaml
ducklake:
  enabled: false
```

Ni `postgres.existingSecret` ni les variables `PG*` ne sont alors exigés, et le pod de pré-vol
lance `python -m armature.deploy.preflight`, qui contrôle les variables, MLflow et S3 sans DuckDB ni
client PostgreSQL. La valeur est vraie par défaut : un chart qui ne la pose pas garde son rendu.
Elle attend un booléen ; le gabarit, et non le schéma des valeurs, refuse tout autre type.

## Fichiers recopiés par `armature chart sync`

Le contrôle de pré-vol lit un script, et Helm valide les valeurs par un schéma. Ces deux
fichiers viennent du paquet Python et sont **recopiés** dans le chart du projet :

```bash
armature chart sync helm/example-pipeline          # écrit les copies
armature chart sync --check helm/example-pipeline  # liste les copies périmées, code 1
```

Résultat : `files/armature/preflight.py` et `values.schema.json`. Le `--check` en CI
garantit que le chart suit la version d'`armature` dont le projet dépend.

## Un rendu sans cluster

Le chart se rend sans accès au cluster (`helm template`, ArgoCD) :

- aucun appel à `lookup`, sauf si `discovery.enabled` est vrai, ce qui n'est **pas** le
  défaut. Cette découverte (version d'Argo, secrets annotés) reste un repli pour un
  `helm install` avec accès au cluster ; sinon `argo.version` et
  `postgres.existingSecret` sont requis ;
- **aucun secret n'est généré** : un rendu sans cluster le régénérerait à chaque
  synchronisation. `secrets.create` (faux par défaut) recopie les valeurs fournies à
  l'installation, jamais d'un fichier versionné, et marque les secrets
  `helm.sh/resource-policy: keep`.

## Pré-vol en double hook

`armature-pipeline.preflight` rend un `ConfigMap` (le script) et un `Pod` de l'image du
pipeline, avec le même environnement que les tâches. Il vérifie la présence des clés de
secrets et l'accès à MLflow, PostgreSQL et S3, sans afficher aucune valeur. Les deux
ressources portent **deux jeux d'annotations** :

- `helm.sh/hook: test`, pour `helm test <release>` ;
- `argocd.argoproj.io/hook: PreSync`, car ArgoCD ignore les hooks Helm quand les siens
  sont présents et n'exécute jamais les hooks de test.

Le `ConfigMap` passe avant le pod (poids Helm `-1`, `sync-wave: "-1"`). Les références de
secrets du pod sont facultatives : une clé absente est signalée par le contrôle plutôt
que de bloquer le démarrage.

## Chart d'exemple et publication

Le dépôt contient un chart d'exemple, `helm/tests/example`, qui sert de modèle. Ses
`Chart.yaml` et `values.yaml` portent le minimum :

```yaml
dependencies:
  - name: armature-pipeline
    version: 0.1.0
    repository: file://../../armature-pipeline   # un projet réel : oci://ghcr.io/qbolliet/charts
```

La CI le rend sans cluster (`helm template`) et valide les manifestes avec `kubeconform`.
La bibliothèque est publiée en OCI : `oci://ghcr.io/qbolliet/charts/armature-pipeline`.

## Voir aussi

- [Rendu Argo et cadences](argo-rendering.md)
- [Contrat de plateforme](../platform-contract.md)
- [Déployer avec Helm](../guides/deploy-helm.md)
- [Déployer avec ArgoCD](../guides/deploy-argocd.md)
- [Référence : deploy](../reference/deploy.md)
- [Référence : cli](../reference/cli.md)
