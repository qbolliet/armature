# CLAUDE.md

Ce fichier guide Claude Code dans ce dépôt.

## Présentation

`forecast-toy` est le backend Kedro d'un projet construit sur le socle `armature`
(https://github.com/qbolliet/armature). Le socle fournit les registres de fraîcheur, l'accès DuckLake,
le suivi MLflow, le rendu Argo, le chart bibliothèque et les pages génériques du site ; ce
dépôt ne contient que ce que le projet modifie.

| Chemin | Contenu |
|---|---|
| `forecast_toy/models/` | méthodologie (aucune dépendance à Kedro, MLflow ou au socle) |
| `forecast_toy/steps/` | étapes de calcul, fonctions pures |
| `forecast_toy/pipelines/` | nœuds et pipelines Kedro, tags (`tags.py`) |
| `config/` | configuration Kedro : `base`, `cloud`, `local`, `test` |
| `helm/forecast-toy-pipeline/` | chart backend (dépendance `armature-pipeline`) |
| `deploy/platform/` | déclaration au dépôt plateforme, copiée sans modification (`armature platform check`) |
| `docs/` | pages modifiables du site ; les pages génériques viennent du plugin |

## Règles

- Les emplacements (tables, registres) sont décrits par les paramètres (`LOCATION`,
  `REGISTRY`) ; le catalogue les répète et `kedro forecast config-check` vérifie
  l'accord.
- Un nœud ne reçoit jamais un dataset qu'il écrit : il construit sa poignée depuis
  `ducklake.catalogs` et la renvoie en sortie.
- Tout nœud porte exactement un tag `experiment.*` et les tags `cadence.*` des cadences qui
  l'exécutent. Après une modification des pipelines ou des cadences :
  `kedro forecast render-argo`.
- Une modification de `forecast_toy/models/` se déclare au verrou méthodologique
  (`methodology lock --bump` ou `--accept`).
- `deploy/platform/` ne porte aucune valeur d'instance (namespace, domaine, bucket,
  registres) : seulement des variables `${…}` dans `instanceValues` et `api`.
- Fichiers rendus, jamais modifiés à la main : `helm/forecast-toy-pipeline/files/`,
  `helm/forecast-toy-pipeline/values.schema.json`, `forecast_toy/methodology.lock`,
  bloc `api` de `deploy/platform/project.yaml` (`kedro forecast api-fragment`).

## Conventions de code

- Type hints systématiques.
- Commentaires internes en français, formulation nominale (`# Vérification des arguments`),
  expliquant le « pourquoi ».
- Docstrings en anglais, style Google (`Args:`, `Returns:`, `Raises:`, `Examples:`).

## Contrôles avant de rendre la main

```bash
uv run pytest
uv run lint-imports
uv run kedro forecast config-check -e cloud
uv run kedro forecast render-argo --check
uv run kedro forecast methodology check
uv run armature chart sync --check helm/forecast-toy-pipeline
uv run armature platform check
uv run kedro forecast api-fragment --check
uv run armature docs build
```
