# Créer un projet

Le template copier d'`armature` génère un projet **backend** complet et fonctionnel : pipeline
Kedro, configuration par environnement, chart backend, workflows de CI, site de documentation
et fragment du dépôt plateforme. Le pipeline généré est un exemple de bout en bout (séries,
prévision naïve par série, et, avec DuckLake, publication de service et maintenance) à remplacer
par celui du projet.

Aucun frontend n'est généré : un projet qui en a un l'ajoute par son propre chart (voir
[Ajouter un frontend](add-frontend.md)). L'exposition à l'API d'une plateforme est facultative
(voir [Exposer ses résultats](expose-results.md)).

## Prérequis

- [uv](https://docs.astral.sh/uv/) et [copier](https://copier.readthedocs.io/) ≥ 9.4
  (`uv tool install copier`) ;
- git.

## Générer

```bash
copier copy --trust gh:qbolliet/armature mon-projet
```

`--trust` autorise la seule tâche du template : `git init` du projet généré (`copier update` a
besoin d'un dépôt git). Aucune tâche n'accède au réseau.

| Question | Défaut | Rôle |
|---|---|---|
| `project_name` | `example-pipeline` | nom du projet (minuscules, chiffres, tirets), chart `<projet>-pipeline` |
| `package_name` | dérivé du projet | paquet Python ; mots-clés et paquets utilisés par le projet refusés |
| `kedro_namespace` | le paquet | groupe de commandes `kedro <namespace> …` et préfixe des résolveurs |
| `github_owner` | `example-org` | propriétaire du dépôt, registres GHCR de l'image et du chart |
| `image_name` | `ghcr.io/<propriétaire>/<projet>` | image du backend |
| `python_version` | `3.13` | seule version prise en charge par le socle |
| `resource_prefix` | le projet | préfixe des ressources partagées (40 caractères au plus) |
| `s3_bucket` | `example-bucket` | bucket des tables et des registres, par défaut : la variable `S3_BUCKET` des pods le remplace au déploiement |
| `s3_endpoint` | `s3.example.org` | point d'accès S3 (sans schéma), par défaut : la variable `AWS_S3_ENDPOINT` le remplace |
| `storage` | `ducklake` | `ducklake` : catalogues DuckLake, publication de service, maintenance ; `none` : tables Parquet, sans base de données |
| `downloads` | non | séries téléchargées par statflows plutôt que simulées ; posée avec `storage: ducklake` |
| `statflows_provider` | — | fournisseur statflows, si téléchargements |
| `serving_reader` | non | un frontend lit le catalogue de service : rôle `<préfixe>_reader` déclaré ; posée avec `storage: ducklake` |
| `api_exposure` | non | exposition à l'API d'une plateforme : dataset au contrat d'exemple, rôle de lecture, bloc `api` de `project.yaml` et commande `api-fragment` ; posée avec `storage: ducklake` |
| `frontend_url` | — | URL du frontend, citée par le site, si lecteur |
| `entry_points` | `[{name: monthly, cron: "0 6 5 * *"}]` | points d'entrée planifiés (cron à cinq champs, contrôlé) |
| `armature_version` | version courante | paquet, workflows réutilisables et chart bibliothèque |

`storage` et `downloads` fixent les extras d'`armature` installés : voir
[Choisir ses briques](choose-bricks.md). Sans DuckLake, le projet n'a ni pipeline de service, ni
maintenance, ni bases ou rôles PostgreSQL, et ses tables sont lues et écrites par un module à lui,
`<paquet>/files.py`.

Les réponses sont enregistrées dans `.copier-answers.yml`, relu par `copier update`.

## Amorcer

Les fichiers rendus par le projet lui-même ne peuvent pas venir du template : verrou uv, DAG du
chart, copies du socle dans le chart, verrou méthodologique. Une fois, après la génération :

```bash
cd mon-projet
uv lock && uv sync --all-extras
uv run kedro mon_projet render-argo                  # helm/<chart>/files/dag-cloud.yaml
uv run armature chart sync helm/mon-projet-pipeline  # values.schema.json, files/armature/
uv run kedro mon_projet methodology lock             # mon_projet/methodology.lock
uv run pytest
```

Puis exécuter le pipeline hors ligne :

```bash
MON_PROJET_TEST_ROOT=.test-run MLFLOW_ALLOW_FILE_STORE=true \
  uv run python -m mon_projet --env test
```

L'environnement `test` n'utilise ni PostgreSQL ni stockage objet : catalogues DuckLake sur
fichiers (ou tables Parquet), registres de fraîcheur et magasin MLflow sous `.test-run/`.

## Ce qui est généré

| Chemin | Contenu | Modifié par le projet |
|---|---|---|
| `<paquet>/models/` | méthodologie (modèle naïf saisonnier, mesures d'exactitude) | oui |
| `<paquet>/steps/`, `<paquet>/pipelines/` | étapes et nœuds Kedro, tags des expériences et cadences | oui |
| `<paquet>/settings.py`, `cli.py` | réglages et commandes construits par le socle | rarement |
| `config/{base,cloud,local,test}/` | catalogue, paramètres, MLflow, rendu Argo | oui |
| `helm/<projet>-pipeline/` | chart backend : gabarits d'une ligne, valeurs commentées | valeurs |
| `deploy/platform/` | déclaration au contrat de projet, copiée sans modification dans un dépôt plateforme | oui (hors bloc `api`, généré) |
| `docs/`, `mkdocs.yml` | pages propres au projet, marqueur des pages générées | oui |
| `.github/workflows/` | appels des workflows réutilisables du socle | rarement |
| `tests/` | câblage, méthodologie, exécution complète en environnement `test` | oui |

Ce que le projet ne modifie pas reste dans le paquet `armature` : chart bibliothèque, pages
génériques du site, commandes, workflows réutilisables.

## Premier push

```bash
git add -A && git commit -m "chore: generate from the armature template"
git remote add origin git@github.com:<propriétaire>/mon-projet.git
git push -u origin main
```

La CI générée lance les tests, construit l'image et le chart, et publie le site.

## Voir aussi

- [Mettre à jour un projet](update-project.md)
- [Déclarer le projet dans un dépôt plateforme](declare-platform.md)
- [Projet d'exemple](../example-project.md)
