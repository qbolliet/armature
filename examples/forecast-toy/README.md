# forecast-toy

Backend Kedro de `forecast-toy`, généré par le template du socle
[armature](https://github.com/qbolliet/armature) (version 0.1.0).

| Étape | Nœud | Rôle |
|---|---|---|
| séries | `simulate_series` | simulation déterministe |
| prévisions | `fit_forecasts` | un modèle naïf saisonnier par série périmée |
| publication | `publish_serving` | catalogue de service, reconstruit en une transaction |
| maintenance | `maintain_ducklake` | compaction et nettoyage, en fin de workflow |

## Amorçage

Après `copier copy`, une seule fois (accès réseau requis pour uv) :

```bash
uv lock && uv sync --all-extras
uv run kedro forecast render-argo              # DAG du chart backend
uv run armature chart sync helm/forecast-toy-pipeline   # copies du socle dans le chart
uv run kedro forecast methodology lock         # verrou méthodologique
uv run pytest
```

Les fichiers produits (`uv.lock`, `helm/forecast-toy-pipeline/files/`, `values.schema.json`,
`forecast_toy/methodology.lock`) sont commités.

## Exécuter hors ligne

```bash
FORECAST_TOY_TEST_ROOT=.test-run MLFLOW_ALLOW_FILE_STORE=true \
  uv run python -m forecast_toy --env test
```

L'environnement `test` n'utilise ni PostgreSQL ni stockage objet : catalogues DuckLake sur
fichiers, registres et MLflow sous `.test-run/`.

## Contrôles

```bash
uv run pytest                                    # -m "not slow" pour exclure l'exécution complète
uv run lint-imports
uv run kedro forecast config-check -e cloud
uv run kedro forecast render-argo --check
uv run kedro forecast methodology check
uv run armature chart sync --check helm/forecast-toy-pipeline
uv run armature docs build
```

## Mettre à jour depuis le template

```bash
copier update --trust
```

Puis régénérer les fichiers rendus (commandes d'amorçage) et relire le diff.

## Déployer

`deploy/platform/` déclare le backend à un dépôt plateforme, où il se copie sans modification
(composant, environnement `cloud`, bases et rôles PostgreSQL, Secrets attendus, exposition du catalogue de service) :
voir son `README.md`. `uv run armature platform check` le contrôle. Sans plateforme, le chart
`helm/forecast-toy-pipeline` s'installe aussi par Helm ou par une autre Application ArgoCD, avec
ses valeurs par défaut complétées par celles de l'instance (image, bucket, point d'accès S3).
