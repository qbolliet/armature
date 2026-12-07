# Ajouter une cadence

`armature` ne connaît **aucune fréquence** d'exécution. Une cadence est un **point d'entrée**
déclaré par le projet : un tag de nœuds et une expression cron. Le rendu en tire un modèle de
DAG dans le `WorkflowTemplate` unique du projet et un `CronWorkflow` qui le lance.

## 1. Taguer les nœuds

Chaque nœud que la cadence doit exécuter porte son tag, à forme libre :

```python
Node(refresh_sources, ..., name="refresh_sources", tags=["experiment.example-01-sources", "cadence.hourly"])
```

Un nœud peut porter plusieurs tags de cadence. Ses dépendances restent celles du pipeline :
le sous-DAG d'un point d'entrée contient les nœuds tagués et les liens entre eux.

## 2. Déclarer le point d'entrée

```yaml
# conf/base/argo.yml
workflow:
  chart: example-pipeline
  chart_environments: [cloud]
  entry_points:
    daily:  {tag: cadence.daily,  schedule: "0 2 * * *"}
    hourly: {tag: cadence.hourly, schedule: "15 * * * *"}
```

`schedule` est une expression cron à cinq champs, validée au chargement, dans le fuseau du
workflow (`schedules.timezone` du chart). Le nom du point d'entrée (`hourly`) devient le nom du
modèle de DAG et le suffixe du `CronWorkflow` (`<workflow.name>-hourly`).

## 3. Rendre et vérifier

```bash
uv run kedro example render-argo --env cloud          # met à jour files/dag-cloud.yaml
uv run kedro example render-argo --env cloud --check  # échoue si le fichier versionné diffère
helm template example helm/example-pipeline --set kedroEnv=cloud | grep -A3 "kind: CronWorkflow"
```

La CI du projet lance `render-argo --check` (entrée `kedro-namespace` du workflow réutilisable de
tests) : un nœud ajouté sans rendu du DAG est détecté avant le déploiement.

## 4. Ajuster sans changer le code

Les valeurs du chart surchargent un point d'entrée sans nouveau rendu :

```yaml
schedules:
  suspend: false
  timezone: Europe/Paris
  entryPoints:
    hourly:
      cron: "45 * * * *"       # autre minute pour cet environnement
      suspend: true            # désactivé ici
```

Chaque point d'entrée accepte `cron`, `suspend`, `activeDeadlineSeconds`,
`startingDeadlineSeconds` et `historyLimit` ; `schedules.defaults` fixe les valeurs communes. Le
schéma de valeurs du chart (`values.schema.json`) refuse toute autre clé.
Une exécution ponctuelle d'un point d'entrée se lance depuis le `WorkflowTemplate`
(`argo submit --from workflowtemplate/<nom> --entrypoint hourly`), avec les paramètres que le
projet déclare dans `workflow.parameters` (par exemple ceux d'un forçage ponctuel).

## Voir aussi

- [Rendu Argo et cadences](../concepts/argo-rendering.md)
- [Chart bibliothèque backend](../concepts/library-chart.md)
