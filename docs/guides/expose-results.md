# Exposer ses résultats

Le pipeline publie ses résultats dans le catalogue DuckLake de service (voir
[Publication de service](../concepts/serving.md)). Rien de plus n'est exigé : `armature`
n'impose ni API ni frontend. Trois façons de lire ce catalogue, cumulables :

| Lecteur | Ce que publie le projet | Ce que fournit la plateforme |
|---|---|---|
| l'API de lecture d'un dépôt plateforme | des datasets au contrat, et le bloc `api` de `project.yaml` | l'API, son rôle de lecture, l'accès S3 en lecture |
| une autre API | ce que cette API lit : tables plates ou datasets au contrat | selon l'API |
| un outil BI | des tables plates (ou des datasets, dont `fact_table` est une table ordinaire) | un rôle `<préfixe>_reader`, l'accès S3 en lecture |

## Par l'API d'un dépôt plateforme

Un dépôt plateforme peut opérer une API de lecture partagée, qui sert tous les catalogues
déclarés par les projets activés. Elle lit des **datasets au contrat** : un schéma par
dataset, dont les métadonnées (libellés, hiérarchies, formats, agrégations) décrivent
l'affichage sans code propre au projet.

### Activer l'exposition

À la création du projet, répondre oui à la question `api_exposure` (posée avec DuckLake). Le
template ajoute :

- un dataset d'exemple, `forecasts_by_series`, sous `serving.DATASETS` de
  `config/base/parameters_serving.yml` ;
- `<paquet>/exposure.py`, qui dit quels catalogues exposer à partir des paramètres ;
- le rôle `<préfixe>_reader` en lecture seule et le bloc `api` de
  `deploy/platform/project.yaml`.

Un projet existant s'y met par `copier update` en changeant la réponse
(`copier update --data api_exposure=true`).

### Le bloc `api` de `project.yaml`

Le bloc est généré à partir des paramètres et ne se modifie pas à la main :

```bash
uv run kedro <namespace> api-fragment           # réécrit le bloc entre ses marqueurs
uv run kedro <namespace> api-fragment --check   # échoue si le bloc est périmé (CI)
uv run kedro <namespace> api-fragment --env demo  # un seul environnement (voir plus bas)
```

```yaml
    # >>> api-fragment : bloc généré, à ne pas modifier à la main
    api:
      catalogs:
        example_serving:
          database: example_serving
          dataPath: s3://${s3.bucket}/example/serving/
          schemas:
          - scores_by_region
          postgres:
            existingSecret: example-reader-password
            userKey: username
            passwordKey: password
    # <<< api-fragment
```

Seuls les catalogues du projet y figurent, avec les datasets déclarés. L'API lit avec le
secret du rôle `<préfixe>_reader`, tenu par l'opérateur PostgreSQL de la plateforme : jamais
avec le compte d'écriture du pipeline. Après un nouveau dataset, relancer `api-fragment`, puis
recopier `deploy/platform/` dans le dépôt plateforme.

### Exposer plusieurs environnements

Un projet dont la recette (ou tout autre environnement) a son propre catalogue de service, dans sa
propre base, expose chaque catalogue dans l'environnement qui déclare sa base : la plateforme refuse
un catalogue dont la base n'est pas déclarée dans le même environnement. Le projet liste ses
environnements dans `ApiExposure(…, environments=("cloud", "demo"))` de `exposure.py`, et donne à
chacun sa paire de marqueurs, nommée d'après lui :

```yaml
  environments:
    cloud:
      # >>> api-fragment cloud : bloc généré, à ne pas modifier à la main
      api: …
      # <<< api-fragment cloud
    demo:
      # >>> api-fragment demo : bloc généré, à ne pas modifier à la main
      api: …
      # <<< api-fragment demo
```

La fonction `catalogs` reçoit les paramètres de l'environnement dont elle écrit le bloc : elle
n'a pas à connaître son nom. `api-fragment` écrit (ou, avec `--check`, contrôle) tous les blocs ;
`--env demo` n'écrit que celui-là. Sans `environments`, le projet garde la paire de marqueurs sans
nom et `--env` choisit seulement l'environnement dont les paramètres sont lus.

### Ajouter un dataset

1. Déclarer le dataset sous `serving.DATASETS` (requête, clé primaire, colonnes et leurs
   métadonnées).
2. `uv run kedro <namespace> config-check` contrôle la déclaration ; un run publie le dataset
   avec les tables plates, dans la même transaction.
3. `uv run kedro <namespace> api-fragment` ajoute le schéma au bloc `api`.

## Par une autre API

Une API maison lit le catalogue de service comme tout lecteur DuckDB, en lecture seule. Elle
peut s'appuyer sur les datasets au contrat (métadonnées comprises) ou sur les tables plates.
Elle se déploie par son propre chart, comme un frontend (voir
[Ajouter un frontend](add-frontend.md)), avec le rôle `<préfixe>_reader`. La réponse
`serving_reader` du template ajoute ce rôle sans l'exposition.

## Par un outil BI

Un outil qui parle SQL attache le catalogue par DuckDB et l'extension `ducklake` :

```sql
INSTALL ducklake; LOAD ducklake;
ATTACH 'ducklake:postgres:dbname=example_serving host=… user=example_reader' AS serving
  (DATA_PATH 's3://example-bucket/example/serving/', READ_ONLY);
SELECT * FROM serving.published.top_items;              -- table plate
SELECT * FROM serving.scores_by_region.fact_table;      -- dataset au contrat
```

Le test `test_read_like_a_bi_tool` du dépôt `armature` reproduit cette lecture (SQLAlchemy et
duckdb-engine, catalogue attaché en lecture seule).

## Voir aussi

- [Publication de service](../concepts/serving.md)
- [Déclarer le projet dans un dépôt plateforme](declare-platform.md)
- [Ajouter un frontend](add-frontend.md)
- [Contrat plateforme](../platform-contract.md)
