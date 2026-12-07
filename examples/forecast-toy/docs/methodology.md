# Méthodologie

## Séries

Les séries sont simulées : niveau, tendance, motif saisonnier et bruit gaussien tiré d'un
générateur initialisé par l'identifiant de la série. Deux exécutions aux mêmes paramètres
écrivent les mêmes observations. Les observations suivent la forme d'une série SDMX
(`series`, `TIME_PERIOD`, `OBS_VALUE`) : une étape de téléchargement peut remplacer la
simulation sans changer l'étape de prévision.

## Prévisions

Chaque série est prévue par un modèle naïf saisonnier (`forecast_toy.models.naive`) :
chaque période future reprend la valeur observée une saison plus tôt, augmentée, avec
`DRIFT`, de la variation saisonnière moyenne de l'historique.

L'exactitude est mesurée sur les `HOLDOUT` dernières périodes, retirées de l'apprentissage :

- **MAE** : erreur absolue moyenne ;
- **MASE** : MAE rapportée à celle de la prévision naïve saisonnière en échantillon ; au-dessous
  de 1, le modèle fait mieux que cette référence.

## Fraîcheur

L'unité de fraîcheur est la **série**. Une série est prévue à nouveau quand :

| Motif | Déclencheur |
|---|---|
| `first` | jamais prévue |
| `new_data` | sa dernière période observée a avancé |
| `fingerprint` | paramètres du modèle ou révision du verrou méthodologique modifiés |
| `forced` | forçage ponctuel (`runtime.FORCE_STEPS`, périmètre `runtime.FORCE_SCOPE.SERIES`) |

## Verrou méthodologique

Le code de `forecast_toy.models.naive` est couvert par le verrou `naive_forecast`
(`forecast_toy/methodology.lock`). Toute modification de ce code fait échouer
`kedro forecast methodology check` jusqu'à sa déclaration :

- `kedro forecast methodology lock --bump naive_forecast` : les prévisions changent,
  chaque série est recalculée à la prochaine exécution ;
- `kedro forecast methodology lock --accept naive_forecast` : réécriture sans effet
  sur les résultats.
