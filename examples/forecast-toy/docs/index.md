# forecast-toy

Backend Kedro de `forecast-toy`, construit sur le socle
[armature](https://github.com/qbolliet/armature). Chaque cadence planifiée enchaîne quatre tâches Argo :

1. **séries** — simulation déterministe des séries (`simulate_series`) ;
2. **prévisions** — un modèle naïf saisonnier par série, recalculé seulement pour les séries
   périmées (`fit_forecasts`) ;
3. **publication** — reconstruction du catalogue de service en une transaction
   (`publish_serving`), tables plates et jeux au contrat de données, lu par le frontend et exposé à l'API de lecture de la plateforme ;
4. **maintenance** — compaction et nettoyage des catalogues DuckLake, en fin de workflow
   (`maintain_ducklake`).

## Démarrer

```bash
uv sync --all-extras
FORECAST_TOY_TEST_ROOT=.test-run MLFLOW_ALLOW_FILE_STORE=true \
  uv run python -m forecast_toy --env test
uv run pytest
```

L'environnement `test` n'utilise ni PostgreSQL ni stockage objet : catalogues DuckLake sur
fichiers, registres de fraîcheur et MLflow sous `.test-run/`.

## Commandes du projet

| Commande | Rôle |
|---|---|
| `kedro forecast config-check -e cloud` | catalogue et paramètres désignent les mêmes emplacements |
| `kedro forecast render-argo [--check]` | DAG du chart backend (`helm/forecast-toy-pipeline/files/`) |
| `kedro forecast methodology check` | verrou méthodologique à jour |
| `kedro forecast invalidate-freshness` | invalidation ponctuelle d'unités |
| `armature chart sync helm/forecast-toy-pipeline` | copies du socle dans le chart |
| `armature docs build` | ce site |

Les pages de la section « Référence du projet » sont générées à chaque construction du site
à partir de la configuration, du chart et des DAG rendus : elles ne sont jamais écrites dans
`docs/`.
