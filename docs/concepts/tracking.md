# Suivi d'exécution

Le suivi (paramètres, métriques, contrôles, rapports) est précieux mais **accessoire** : un serveur MLflow injoignable, une métrique non finie ou une expérience manquante ne doivent jamais interrompre un calcul ni masquer sa vraie erreur. Tout le suivi d'`armature` obéit à ce principe : au pire, un avertissement dans les journaux, jamais une exception.

## Le protocole `RunTracker`

Les étapes ne connaissent pas MLflow : elles reçoivent un objet respectant le protocole `RunTracker`, volontairement réduit à ce que `kedro-mlflow` utilise lui-même :

`log_params`, `log_metrics(metrics, step=None)`, `log_dict`, `log_table`, `log_text`, `set_tags`, ainsi que `__enter__` / `__exit__`.

Le protocole est structurellement identique à celui que déclarent les paquets de méthodologie pour eux-mêmes : on peut leur passer un tracker d'`armature` sans qu'ils dépendent de ce paquet.

| Implémentation | Usage |
|---|---|
| `NullTracker` (`NULL_TRACKER`) | objet nul, défaut de tout appelant : supprime les `if tracker is not None`. Son `__exit__` ne masque jamais une exception métier |
| `CapturingTracker` | décorateur qui transmet tout à un tracker interne **et mémorise** métriques, paramètres, tags, tables, dictionnaires et textes : c'est la source des [rapports de run](run-report.md), reconstruits sans relire les données |
| `RecordingTracker` | enregistre les appels pour les rejouer plus tard (worker d'un autre processus) |
| `MlflowTracker` | ouvre son propre run MLflow (import paresseux) ; toute écriture est gardée, et une défaillance le dégrade en no-op pour le reste du run |
| `ActiveRunTracker` | écrit dans le run **déjà actif**, ouvert par le hook MLflow ; no-op s'il n'y en a pas |

`get_tracker(tracking_uri, experiment, ...)` renvoie un `MlflowTracker`, ou `NULL_TRACKER` si l'URI est vide, si `mlflow` n'est pas installé (extra `mlflow`) ou si le serveur ne répond pas à une sonde. La variable `MLFLOW_TRACKING_URI` l'emporte sur l'argument.

## Hook MLflow gardé

`kedro-mlflow` ouvre un run par `kedro run` (donc un par tâche Argo) mais laisse remonter ses erreurs : un serveur injoignable fait échouer la création du contexte Kedro, un serveur perdu en cours de route fait échouer le nœud suivant. `GuardedMlflowHook` le remplace (le point d'entrée du plugin est désactivé dans les réglages) :

- il **sonde** l'URI avec des délais courts avant tout ; sans URI ou sans réponse, le suivi est désactivé pour la session avec un avertissement et les datasets MLflow du catalogue sont neutralisés ;
- chaque hook de `kedro-mlflow` est appelé dans une garde : une exception est journalisée et désactive le suivi pour le reste de la session, elle n'atteint jamais le runner.

Le pipeline termine alors son calcul avec le même code de sortie, suivi ou non.

### Ordre des hooks

`project_settings(namespace, ...)` enregistre `RunHooks` **puis** `GuardedMlflowHook`. Pluggy appelle en premier le hook enregistré en dernier : le run MLflow est donc ouvert avant que `RunHooks` ne l'étiquette (son `before_pipeline_run` est de plus `trylast`). `RunHooks` :

- nomme le run `<tâche>-<WORKFLOW_ID>` (`<tâche>-local` hors workflow) et pose les tags `workflow_id`, `git_sha`, `image_tag`, `kedro_env`, `node`, `forced` ;
- injecte dans `params:runtime` le `N_JOBS` résolu et, dans `params:tracking`, le contexte de la tâche (workflow, environnement, image, liens, début), pour que les nœuds ne lisent jamais l'environnement ;
- sur échec d'un nœud, sauvegarde les sorties de suivi et publie la description réduite de l'échec si le rapport n'a pas été publié.

## Un run par nœud, des unités dans ce run

Un run MLflow correspond à une **tâche** (un nœud), pas à une unité de travail. Un nœud qui calcule plusieurs unités (éditions, contextes) les journalise toutes dans son run grâce à `node_unit_runs(tracker, unit_step=...)` :

```python
runs = node_unit_runs(tracker, unit_step=lambda label: int(label[1:]))   # "E2017" -> 2017
with runs("E2017", {"edition": "E2017"}) as run:
    run.tracker.log_metrics({"scores/rows": 120.0})
```

Chaque unité reçoit un `UnitTracker` :

- ses **métriques** gardent leur nom et prennent comme *step* MLflow le **pas de l'unité**, calculé par `unit_step` (fourni par le projet : une année lue dans le libellé, par exemple). Chaque métrique dessine alors un point par unité au lieu d'être écrasée ;
- ses **tags, paramètres et chemins d'artefacts** sont préfixés par le libellé (`E2017/edition`) : un tag serait écrasé et MLflow refuse de changer un paramètre déjà journalisé.

## Ordre de fin de nœud : registres, rapport, échec

`finish_step` impose un ordre à tous les nœuds :

1. les **registres de fraîcheur** sont sauvegardés (pour les seules unités écrites) ;
2. le **rapport** est publié (`NodeReporting.publish`, qui ne lève jamais) ;
3. **ensuite seulement**, l'échec de l'étape est levé.

Pourquoi ? Kedro ne sauvegarde pas les sorties d'un nœud qui lève, et dans un ordre qu'il ne garantit pas : les registres sont donc sauvés dans le nœud lui-même. Et publier avant de lever permet qu'un run en échec porte son rapport : la cause se lit dans MLflow, à côté du run qu'elle a terminé. L'exception porte `step_result` et `report_published` pour le hook d'erreur.

## Runs orphelins

Un pod tué (mémoire, délai) ne peut pas fermer son run, qui resterait `RUNNING` sans rapport. En fin de workflow, la [maintenance](maintenance.md) appelle `close_stale_runs(workflow_id, experiments, ...)` : les runs du workflow encore `RUNNING` reçoivent la description `❌ <nœud> — échec`, le tag `health=failed` et le statut `FAILED`. Sans `workflow_id` (exécution locale), rien n'est fait.

## Parallélisme intra-pod

Quand des unités sont indépendantes, `armature.parallel` les calcule dans des processus `loky` :

- `resolve_n_jobs` : valeur configurée si positive, sinon `NUM_CPU` (CPU alloués au pod), sinon `os.cpu_count()`. Le hook résout ce nombre une fois et le passe en paramètre ;
- `parallel_map(func, items, n_jobs)` renvoie les résultats **dans l'ordre d'arrivée**. `n_jobs=1` emprunte la même enveloppe (un seul fil BLAS), pour que le résultat ne dépende pas du nombre de processus ; le backend `threading` est interdit pour le calcul ;
- le **processus parent est le seul écrivain** des tables et des registres, et le seul à parler au serveur de suivi : un worker journalise dans un `RecordingTracker` que le parent rejoue. `ArtifactCollector` (`armature.tracking.base`) garde, par chemin, l'artefact du contexte de plus haut rang du plan, pour obtenir ce qu'une exécution séquentielle aurait laissé.

## Voir aussi

- [Rapport de run](run-report.md) : contrôles, verdict, description et rapport HTML.
- [Registres de fraîcheur](freshness.md) : ce que le nœud sauvegarde avant de publier.
- [Maintenance](maintenance.md) et [rendu Argo](argo-rendering.md).
- [Architecture](architecture.md)
- [Référence `tracking`](../reference/tracking.md), [référence `kedro`](../reference/kedro.md) et [référence `parallel`](../reference/parallel.md)
