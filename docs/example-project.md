# Projet d'exemple

[`examples/forecast-toy`](https://github.com/qbolliet/armature/tree/main/examples/forecast-toy)
est un projet généré par le template d'`armature`, tel quel, avec ses réponses enregistrées
dans `.copier-answers.yml` et les fichiers de son amorçage. C'est un pipeline hors ligne de
prévision jouet :

1. **séries** — trois séries trimestrielles simulées, déterministes (unité de fraîcheur : la
   série) ;
2. **prévisions** — un modèle naïf saisonnier par série, recalculé seulement pour les séries
   périmées, exactitude mesurée sur les dernières périodes ;
3. **publication** — observations, prévisions et dernières prévisions dans le catalogue de
   service, et le dataset au contrat `forecasts_by_series`, exposé à l'API d'une plateforme
   (réponse `api_exposure: true`) ;
4. **maintenance** — compaction et nettoyage des catalogues DuckLake en fin de workflow.

Il exerce la fraîcheur, le verrou méthodologique (sur le module du modèle), les contrôles du
rapport de run, le rendu Argo (cadences mensuelle et trimestrielle), le chart backend et la
déclaration à une plateforme (`deploy/platform/`, bloc `api` compris), sans accès réseau.

[Ouvrir le site de l'exemple](https://qbolliet.github.io/armature/example/){ .md-button }

Ce site est construit par `armature docs build` dans l'exemple et publié sous `/example/` : ses
pages « Référence du projet » (paramètres, catalogue, cadences et DAG, valeurs du chart, liens,
pipeline interactif) sont générées par le plugin mkdocs à chaque construction.

## L'exécuter

```bash
cd examples/forecast-toy
uv sync --all-extras
FORECAST_TOY_TEST_ROOT=.test-run MLFLOW_ALLOW_FILE_STORE=true \
  uv run python -m forecast_toy --env test
uv run pytest
```

## Le tenir à jour

L'exemple est le rendu exact du template courant : `tests/template/test_example_freshness.py`
le vérifie. Après une modification du template :

```bash
UPDATE_EXAMPLE=1 uv run pytest tests/template/test_example_freshness.py
cd examples/forecast-toy
uv lock && uv run kedro forecast render-argo && uv run armature chart sync helm/forecast-toy-pipeline
uv run kedro forecast api-fragment --check && uv run armature platform check
```

## Voir aussi

- [Créer un projet](guides/create-project.md)
- [Exemple : prévision du PIB et des finances publiques](examples/gdp-forecast.md)
