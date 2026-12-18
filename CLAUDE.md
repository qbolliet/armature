# CLAUDE.md

Ce fichier guide Claude Code (claude.ai/code) dans ce dépôt.

## Présentation

`armature` est le squelette de mise en production du **backend** des pipelines Kedro :
registres de fraîcheur, suivi MLflow jamais bloquant et rapports de run, verrou
méthodologique, rendu Argo Workflows, chart Helm bibliothèque, contrôle de la déclaration d'un
projet à une plateforme, commandes `kedro <namespace> …`, workflows GitHub réutilisables et
plugin mkdocs. Deux extras y ajoutent
DuckLake (tables, curseurs, publication de service, maintenance) et le téléchargement par
statflows. Les projets l'importent ; il n'importe aucun projet.

| Chemin | Contenu |
|---|---|
| `armature/` | le paquet (`freshness`, `tracking`, `steps`, `kedro`, `deploy`, `methodology`, `parallel`, `docs_site`, `chart_files`, `cli`, `extras`, `runtime` ; extra `ducklake` : `ducklake`, `serving`) |
| `helm/armature-pipeline/` | chart Helm bibliothèque, versionné avec le paquet |
| `helm/tests/example/` | chart backend d'exemple, rendu et validé par la CI |
| `tests/` | suite de tests, projet Kedro jouet compris |
| `docs/` | site mkdocs, en français (référence de l'API exceptée) |
| `.github/workflows/` | workflows réutilisables (`reusable-*.yml`) et CI du dépôt |
| `copier.yml`, `template/` | template copier d'un projet backend (ce que le projet modifie) |
| `examples/forecast-toy/` | projet généré par le template, avec ses fichiers d'amorçage |

## Cœur et extras

| Brique | Modules |
|---|---|
| cœur | tout le reste, dont `freshness` (registres et leur stockage JSON), `kedro.registry_dataset`, `deploy.preflight`, `deploy.platform` (schéma du contrat de projet, `armature platform check`, bloc `api`) |
| extra `ducklake` | `ducklake`, `serving`, `steps.{serving,maintenance}`, `kedro.datasets`, `kedro.pipelines.maintenance` |
| extra `downloads` (inclut `ducklake`) | `steps.downloads`, `kedro.client_dataset` |

- Le cœur n'importe ni ces modules, ni `dt_ducklake_manager`, ni `statflows` : contrat
  `core-without-extras` de `.importlinter`, dont la liste de modules est à compléter quand un
  module du cœur est ajouté (`tests/test_extras.py` échoue sinon), et job de CI « Cœur sans
  extra ».
- Un import de paquet d'extra se fait à l'usage, sous `with requires_extra("<extra>"):`
  (`armature/extras.py`) : l'erreur nomme l'extra à installer.
- DuckLake ou rien : aucune abstraction de base de données dans le cœur. Un projet sans
  DuckLake écrit ses propres tables.
- Le format des registres de fraîcheur (chemins, texte JSON, `sanitize_shard`) est un contrat
  avec les projets en production : `tests/golden/registries/` n'est jamais régénéré.
- Les variables d'environnement lues par `armature` forment un contrat relevé par les projets :
  celles de S3 se lisent par `freshness.storage.S3_ENVIRONMENT` ; le résolveur
  `<namespace>.env` n'en lit que la liste fermée `kedro.config.READABLE_ENV_VARIABLES`
  (`S3_BUCKET`, `AWS_S3_ENDPOINT` comprises).
- Le schéma du contrat de projet (`deploy/schemas/project.v<N>.schema.json`) est la copie de
  celui du dépôt plateforme : une nouvelle version du contrat ajoute un fichier, sans modifier
  les précédents.

## Règle « aucun nom de domaine »

`armature` reste générique : aucun nom de domaine, de source de données, de projet ou de
plateforme dans le code, les tests, les commentaires, les docstrings, les valeurs par défaut
du chart ni la documentation. Les exemples utilisent des noms neutres : régions, items,
séries, éditions (`E2017`), modèles, scores, namespace `example`, chart `example-pipeline`.
Les contrats d'import (`.importlinter`, `uv run lint-imports`) interdisent l'import d'un
projet.

Ce qu'un projet doit fournir lui est **passé en argument** ou déclaré dans sa configuration
(voir les points d'extension). Ne jamais ajouter de registre global ni de valeur qui présage
d'un projet.

Ne jamais citer dans le code, les commentaires ou les docstrings un identifiant ou un
paragraphe d'un document d'architecture ou de spécification : décrire explicitement la règle,
sa motivation et les valeurs attendues à l'endroit où elles servent.

## Points d'extension

| Point | Forme |
|---|---|
| Identité du projet | `armature.kedro.settings.project_settings(namespace, test_root_env=…, scope_filters=…, extra_config_patterns=…, conf_source=…)` : résolveurs `<namespace>.env` et `<namespace>.test_root`, fusion « soft » des paramètres, hooks `RunHooks` puis `GuardedMlflowHook`, hook natif de kedro-mlflow désactivé |
| Commandes | `armature.kedro.cli.make_cli(namespace, expected_datasets=…, extra_checks=…, lock=…, invalidation=…, api_exposure=…, extra_commands=…)` : `config-check`, `render-argo`, `docs-config`, `methodology` (si `lock`), `invalidate-freshness` (si `invalidation`), `api-fragment` (si `api_exposure`) ; la commande `run` des pods est importée par `<paquet>/cli.py` |
| Cadences | `argo.yml` → `workflow.entry_points.<nom>: {tag, schedule}` ; tag et cron libres, aucune fréquence connue d'`armature` (cron contrôlé à cinq champs) |
| Planification des téléchargements | protocole `QueryPlanner` (requêtes ordonnées, clé de fragment du registre, référentiels ; aucune entrée-sortie hors du client injecté) et `run_download(planner, client_factory, table, …)` |
| Publication de service | `publish_serving(tables, context, catalog, mode=, years=, quality_queries=, datasets=)` ; gabarits SQL `string.Template` ; `ServingContext` : sources, table vide typée pour une source facultative absente, fragments SQL et prélude du projet, éventuellement par une fabrique ; datasets au contrat (`serving.DATASETS`) dans la même transaction, contrôlés par `dataset_declaration_errors` |
| Exposition à une API | `ApiExposure(catalogs)` passé à `make_cli(api_exposure=…)` : commande `api-fragment [--check]`, bloc `api` de `deploy/platform/project.yaml` entre ses marqueurs |
| Rapport de run | `SectionsRegistry` : étape → (chiffres clés, sections) |
| Périmètre du forçage ponctuel | `ScopeFilter(name, dimensions, by_prefix)` ; clé `FORCE_SCOPE.<NAME>` des paramètres d'exécution |
| Pas d'une unité suivie | `node_unit_runs(tracker, unit_step=…)` ; dans le catalogue, `unit_step: <module>.<fonction>` du dataset `mlflow.metrics.{node}` |
| Verrou méthodologique | `MethodologyLock(path, sources={nom: ("paquet.module[::Objet]", …)}, command=…)` |
| Contrôle catalogue / paramètres | `expected_datasets(params)` et `extra_checks(params, config)` fournis par le projet ; un dataset du projet se compare par sa méthode `designation()` |
| Invalidation des empreintes | `Invalidation(steps=(InvalidableStep(name, dimensions, names), …), scope_filters, qualifiers)` |
| Site de documentation | pages du projet et pages injectées par le plugin mkdocs `armature` |
| Chart backend | dépendance `armature-pipeline`, gabarits d'une ligne `(dict "root" $ "values" .Values "dag" …)`, copies tenues par `armature chart sync` ; `ducklake.enabled: false` sans DuckLake |
| Frontend | **aucun** : chart applicatif du projet ou frontend mutualisé de la plateforme |

## Template et exemple

- Règle de partage : ce qu'un projet modifie vit dans `template/`, ce qu'il ne modifie pas
  vit dans le paquet. Les pages génériques du site viennent du plugin (marqueur `"armature:"`
  de `nav`) et ne sont jamais générées dans `docs/`.
- `examples/forecast-toy` est le rendu exact du template : toute modification de `template/`
  se reporte par `UPDATE_EXAMPLE=1 uv run pytest tests/template/test_example_freshness.py`,
  puis les commandes d'amorçage dans l'exemple (`uv lock`, `render-argo`, `chart sync`,
  `methodology check`).
- Les questions `storage` (`ducklake` ou `none`) et `downloads` (posée avec DuckLake) fixent les
  extras et les fichiers générés ; la variable calculée `ducklake` les conditionne. Toute
  modification vaut pour chaque cas d'`ANSWER_SETS`, dont `files` (sans DuckLake) et `exposure`
  (`api_exposure`).
- `deploy/platform/` d'un projet généré se copie sans retouche dans un dépôt plateforme : aucune
  valeur d'instance, seulement des variables `${…}` du contrat dans `instanceValues`.
  `armature platform check` le contrôle (CI du projet et tests du template). Sans
  `api_exposure`, aucun fichier généré ne mentionne l'API.
- Les noms de sources réelles ne figurent que dans la page `docs/examples/gdp-forecast.md`,
  hors alias de fournisseur de statflows (question `statflows_provider` du template).

## Conventions de code

### Style et typage
- **Type hints** systématiques (`typing`, `pandas`, `numpy`).
- **API sklearn** pour les transformateurs (`fit()`, `transform()`…), quand elle s'applique.

### Commentaires internes (FRANÇAIS)
- En **français**, formulations nominales :
  - ✅ `# Vérification des arguments`
  - ❌ `# Vérifier les arguments`
- Expliquer le « pourquoi » plutôt que le « quoi » quand le code est clair.

### Docstrings (ENGLISH)
- Style **Google** obligatoire : description, `Args:`, `Returns:`, `Raises:`, `Examples:`
  (doctest quand c'est possible).
- Le site est construit en mode strict : une docstring mal formée fait échouer
  `uv run mkdocs build --strict`.

## Tests

- `uv run pytest` lance toute la suite, tests de bout en bout (`slow`) compris.
- Marqueurs `ducklake` et `downloads` : tests qui exigent l'extra, ignorés sans lui. Les tests
  qui utilisent une fixture DuckLake sont marqués d'office par `tests/conftest.py`.
- Pas d'`__init__.py` à la racine de `tests/` (mode d'import *prepend*) : noms de fichiers de
  test uniques dans tout `tests/`, aides partagées importées par `from conftest import …`.
- Les fixtures communes vivent dans `tests/conftest.py` (catalogues DuckLake sur fichiers,
  projet Kedro de configuration `configtoy`, commande Helm).
- Les tests Helm cherchent `helm` dans `HELM_BIN`, puis le `PATH`, puis `wsl -e helm` ; sans
  Helm, ils sont ignorés.
- Une sortie de référence (`golden/`) ne change qu'avec le code qui la produit.
- Les aides du template (`snapshot_template`, `render_project`, `ANSWER_SETS`) vivent dans
  `tests/conftest.py`. Le smoke du template (marqueur `template`, exclu par défaut, réseau,
  Helm et kubeconform requis) se lance par `uv run pytest -m template`.

## Contrôles avant de rendre la main

```bash
uv run pytest
uv run lint-imports
uv run armature chart sync --check helm/tests/example
uv run mkdocs build --strict
helm lint helm/armature-pipeline && helm dependency build helm/tests/example && helm lint helm/tests/example
uv run pytest -m template   # si `copier.yml`, `template/` ou le socle utilisé par les projets change
```

## Versions des charts

Une étiquette `vX.Y.Z` ne publie que des charts de version `X.Y.Z` (garde de `charts.yml` et de
`reusable-helm.yml`, au bloc `run` identique). Une étiquette n'est jamais réutilisée : une
republication est une nouvelle version.

## Git

Ne jamais créer de commit, de tag ni de push : l'utilisateur relit le diff et commite
lui-même. Proposer des messages Conventional Commits en anglais, avec la commande `git add`
exacte de chacun.
