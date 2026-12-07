# Rendu Argo et cadences

`armature` ordonnance un pipeline Kedro avec Argo Workflows sans jamais figer de
fréquence : le DAG vient des pipelines Kedro, les cadences sont des **points d'entrée**
déclarés par le projet, et le déploiement (image, secrets, délais) appartient au chart
Helm. Cette page explique comment ces trois morceaux s'articulent.

## Pourquoi un rendu en données

Helm ne sait pas calculer un DAG Kedro, et Kedro ne doit pas connaître le déploiement.
Le rendu fait donc la jonction par un fichier de **données** versionné :

```mermaid
flowchart LR
    P[Pipelines Kedro + tags] --> A[argo-kedro get_argo_dag]
    C[argo.yml : bloc workflow] --> R[kedro ns render-argo]
    A --> R
    R --> F[helm/chart/files/dag-env.yaml]
    F --> H[chart bibliothèque]
    V[values.yaml du projet] --> H
    H --> W[WorkflowTemplate + CronWorkflow]
```

Le DAG est calculé par `argo-kedro` à partir des tags des nœuds. La seule fonction qui
dépend de son API est `build_dag` (`armature.deploy.render`) : si `argo-kedro` change, un
seul endroit est à adapter. Le rendu enrichit ensuite chaque tâche (expérience MLflow,
ressources, dépendances, reprises, mutex) et écrit le résultat sans horodatage ni SHA :
la sortie est **déterministe**.

## Le fichier de données

`kedro <ns> render-argo` écrit un fichier par environnement Kedro de
`workflow.chart_environments`, dans `helm/<chart>/files/dag-<env>.yaml`. Extrait :

```yaml
formatVersion: 1
kedroEnv: prod
podPipeline: __default__
systemMetrics: {enabled: true, samplingSeconds: 30}
entryPoints:
- name: daily
  tag: cadence.daily
  cron: 15 1 * * *
  tasks:
  - {name: fetch-items, node: fetch_items, experiment: example-01-fetch, cpu: 1, mem: 2, retries: 0}
  - {name: publish-views, node: publish_views, experiment: example-03-serving, cpu: 1, mem: 2, retries: 1, depends: (fetch-items.Succeeded || fetch-items.Failed), mutex: example-serving}
mutexes: [example-serving]
exit: {name: maintain-ducklake, node: maintain_ducklake, experiment: example-00-ops, cpu: 1, mem: 2, retries: 1, mutex: example-maintenance}
```

`formatVersion: 1` est vérifié par le chart, qui refuse un format inconnu. En CI,
`kedro <ns> render-argo --check` n'écrit rien : il compare le rendu aux fichiers versionnés
et échoue avec le diff si l'un d'eux diffère ou manque. Un DAG périmé ne peut donc pas
être déployé sans que la CI le signale.

## Points d'entrée et cadences

Les points d'entrée se déclarent dans le bloc `workflow` de `argo.yml` :

```yaml
workflow:
  chart: example-pipeline
  chart_environments: [prod]
  entry_points:
    daily:   {tag: cadence.daily,   schedule: "15 1 * * *"}
    weekly:  {tag: cadence.weekly,  schedule: "0 2 * * 1"}
    monthly: {tag: cadence.monthly, schedule: "0 3 1 * *"}
```

Le nom, le tag et l'expression cron sont **libres**. `armature` ne connaît aucune
fréquence : `daily`, `weekly` et `monthly` ci-dessus ne sont que des noms. Chaque point
d'entrée exécute les nœuds portant son tag (un nœud peut porter plusieurs tags et donc
appartenir à plusieurs points d'entrée) ; seul le **format** du cron est contrôlé (cinq
champs), sa validité est jugée par Argo. Un point d'entrée qui ne sélectionne aucun nœud
fait échouer le rendu.

!!! tip "Ajouter une cadence"
    Ajouter une cadence, c'est déclarer un point d'entrée, tagger les nœuds concernés et
    relancer `render-argo`. Aucun code d'`armature` n'est touché (voir
    [Ajouter une cadence](../guides/add-cadence.md)).

## Ce que le rendu enrichit

- **Machines.** `argo.yml` définit `machine_types` (`cpu`, `mem` en Gio) et
  `default_machine_type`. Requêtes et limites sont égales : un dépassement mémoire est
  prévisible et isolé à la tâche.
- **Reprises.** `workflow.retries.default` et `workflow.retries.nodes` (motifs `fnmatch`,
  premier gagnant) fixent les reprises sur erreur d'infrastructure uniquement (pod évincé,
  nœud perdu), jamais sur erreur applicative.
- **Dépendances.** Par défaut tolérantes (`(x.Succeeded || x.Failed)`) : chaque étape lit
  des données validées et décide, par ses registres de fraîcheur, ce qu'elle recalcule.
  Les dépendances strictes (`x.Succeeded`) se déclarent dans
  `workflow.strict_dependencies`. Les dépendances vers des nœuds hors du point d'entrée
  disparaissent.
- **Mutex.** Le tag `mutex.<nom>` sérialise la tâche entre exécutions concurrentes (une
  publication partagée par plusieurs points d'entrée, par exemple). Le chart génère une
  enveloppe `locked-<nom>` par mutex.
- **Gestionnaire de fin.** Le nœud tagué `onexit` sort des DAG et devient le `onExit` du
  workflow, quelle que soit l'issue : c'est la place de la [maintenance](maintenance.md).
- **Expérience MLflow.** Le tag `experiment.<nom>` donne `MLFLOW_EXPERIMENT_NAME` du pod.

## Du fichier aux ressources

Le chart bibliothèque ([library-chart.md](library-chart.md)) produit **un seul**
`WorkflowTemplate` (un template DAG par point d'entrée, un template conteneur générique,
une enveloppe par mutex, le `onExit`) et **un `CronWorkflow` par point d'entrée**, nommé
`<workflow.name>-<point d'entrée>`. Le cron du fichier est la valeur par défaut ; on le
surcharge, ainsi que `suspend` ou les délais, dans les valeurs Helm
(`schedules.entryPoints.<nom>`), sans re-rendre le DAG.

Chaque pod exécute un nœud : la commande est `workflow.command` (typiquement
`["python", "-m", "<paquet>"]`) suivie de `--pipeline=__default__ --env=<kedroEnv>
--nodes=<nœud>`. La commande `run` du projet est celle d'`armature` (`python -m <paquet>`
fonctionne) et transmet `--params` à la session.

## Paramètres de forçage

`workflow.parameters` (liste de `{name, value}`) ajoute des paramètres au
`WorkflowTemplate`, à côté de `image-tag`, et `workflow.kedroParams` les transmet à Kedro
par `--params` (la valeur peut référencer un paramètre du workflow, par exemple
`workflow.parameters.force-steps`). Une exécution ponctuelle (rattrapage, recalcul forcé) se soumet alors avec
le point d'entrée voulu :

```bash
argo submit --from workflowtemplate/example-pipeline --entrypoint weekly -p image-tag=sha-1a2b3c4
```

## Voir aussi

- [Chart bibliothèque](library-chart.md)
- [Maintenance](maintenance.md)
- [Fraîcheur](freshness.md)
- [Ajouter une cadence](../guides/add-cadence.md)
- [Déployer avec Helm](../guides/deploy-helm.md)
- [Référence : deploy](../reference/deploy.md)
- [Référence : kedro](../reference/kedro.md)
