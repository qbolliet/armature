# Exploitation

## Cadences

| Point d'entrée | Cron |
|---|---|
| `monthly` | `0 6 5 * *` |
| `quarterly` | `0 6 10 1,4,7,10 *` |

Les cadences sont déclarées dans `config/base/argo.yml` (`workflow.entry_points`) ; chaque
nœud porte le tag `cadence.<nom>` des cadences qui l'exécutent (`forecast_toy/pipelines/tags.py`).
Après toute modification des pipelines ou des cadences : `kedro forecast render-argo`.

## Contrôles du rapport de run

Chaque tâche publie un rapport (description du run MLflow et artefact HTML). Les contrôles de
`tracking.CHECKS` y comparent une métrique à un seuil :

| Nœud | Métrique | Seuil | Gravité |
|---|---|---|---|
| `simulate_series` | `freshness/units_candidates` | > 0 | erreur |
| `fit_forecasts` | `freshness/units_candidates` | > 0 | erreur |
| `fit_forecasts` | `forecasts/holdout/mase_max` | ≤ 2 | alerte |
| `publish_serving` | `serving/forecasts/rows` | > 0 | erreur |

## Forcer un recalcul

```bash
argo submit --from workflowtemplate/forecast-toy --entrypoint monthly \
  -p force-steps=forecasts -p "force-series=S01;S02"
```

Les paramètres `force-steps` et `force-series` du WorkflowTemplate sont transmis à Kedro
(`runtime.FORCE_STEPS`, `runtime.FORCE_SCOPE.SERIES`) par `workflow.kedroParams` des valeurs
du chart.

Ou, sans attendre une exécution : `kedro forecast invalidate-freshness --step
forecasts --series S01` marque les séries périmées pour la prochaine cadence.

## Déploiement

Le dossier `deploy/platform/` est le fragment à reporter dans le dépôt plateforme
(Application ArgoCD, valeurs d'environnement, bases et rôles PostgreSQL, Secrets attendus).
Une nouvelle version se déploie par une PR de ce dépôt (`targetRevision` et `image.tag`).
