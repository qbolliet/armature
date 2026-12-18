# Publication de service

La couche de service est un **catalogue DuckLake dédié**, lu par l'outil de restitution
(BI, tableau de bord) directement ou à travers une API. Le pipeline produit des tables
analytiques normalisées ; un tableau de bord a besoin de tables larges, libellées et prêtes à
l'affichage. Une étape générique les dérive par des requêtes SQL et les publie
**atomiquement** :

- des **tables plates**, dans le schéma de service : le cas par défaut ;
- au besoin, des **datasets au contrat**, un schéma chacun, que lit une API qui suit ce
  contrat (voir [Exposer ses résultats](../guides/expose-results.md)).

!!! note "Extra `ducklake`"
    La publication de service requiert DuckLake : voir
    [Choisir ses briques](../guides/choose-bricks.md).

## Pourquoi un catalogue dédié

- Les tables de service sont jetables et reconstruites : elles ne polluent pas les
  catalogues de calcul de snapshots de publication.
- L'outil de restitution n'attache qu'**un** catalogue, avec un rôle PostgreSQL en lecture
  seule sur sa seule base de métadonnées (moindre privilège). Ce rôle et l'accès en lecture
  au stockage objet sont fournis par la plateforme et configurés côté outil, **jamais** dans
  le pipeline, qui écrit avec les mêmes identifiants que les autres catalogues.
- DuckLake apporte l'isolation par snapshot : la publication est atomique sans mécanisme
  supplémentaire (ni table temporaire, ni `RENAME`, ni copie dans une autre base).

## `ServingCatalog` : une transaction

`ServingCatalog(location, pg, s3, sources)` est une poignée **paresseuse** : rien ne se
connecte à l'instanciation. `connect()` ouvre une session DuckDB qui attache le catalogue
de service en écriture (base créée si absente) et les catalogues sources en
`READ_ONLY`, sous leur alias, pour que les requêtes les référencent directement.

`publish()` écrit **toutes** les tables dans **une seule transaction** :

```mermaid
sequenceDiagram
    participant P as publish
    participant D as Catalogue de service
    participant L as Lecteur BI
    P->>D: BEGIN
    P->>D: table 1, table 2, ... (CREATE, ALTER, INSERT)
    L->>D: lecture : ancien snapshot
    P->>D: before_commit (contrôles)
    P->>D: COMMIT
    L->>D: lecture : nouvel état complet
```

Un lecteur concurrent reste **isolé** : il voit l'état précédent jusqu'au `COMMIT`, puis le
nouvel état en entier. Toute erreur (une table, le contrôle `before_commit`, le commit)
déclenche un `ROLLBACK` complet et une `ServingPublicationError` portant le nom de la table
en cause : le tableau de bord reste sur l'état précédent, cohérent.

## `ServingTableSpec`

Chaque table est décrite par `ServingTableSpec(name, sql, partitioned, sort_by,
partition_by)` :

- `partitioned` partitionne la table par `partition_by` (`year` par défaut) ;
- `sort_by` fixe l'ordre d'insertion : les statistiques min/max des fichiers permettent à
  l'outil d'élaguer les fichiers lus quand il filtre sur ces colonnes.

## Modes de publication

`MODES = ("full", "by_year")` :

- **`full`** : chaque table est recréée (schéma seul par `LIMIT 0`, partitionnement, puis
  insertion triée) ;
- **`by_year`** : pour les tables partitionnées déjà présentes dont les colonnes sont
  inchangées, seules les années demandées sont remplacées (`DELETE` puis `INSERT`). Toute
  autre table, y compris une table dont les colonnes ont changé, **retombe en `full`**.
  Ce mode exige `years` non vide.

## L'étape `publish_serving`

`publish_serving(tables, context, catalog, *, mode, years, quality_queries, tracker)`
rend les requêtes puis publie. Les tables se déclarent par un gabarit SQL au format
`string.Template` (`$nom` ou `${nom}`) :

```yaml
serving:
  TABLES:
    top_items:
      SQL: "SELECT region, item, score FROM $scores WHERE score > $min_score"
      PARTITIONED: false
      SORT_BY: [region, item]
```

Les variables viennent d'un `ServingContext`, fourni par le projet :

```python
from armature.steps.serving import ServingContext, SourceTable

context = ServingContext(
    sources={"scores": SourceTable("results", "scores"),
             "labels": SourceTable("refs", "labels")},
    fragments={"min_score": "0.5"},
    optional_sources={"labels": {"code": "VARCHAR", "label": "VARCHAR"}},
    prelude=["CREATE OR REPLACE TEMP MACRO clip(x) AS greatest(x, 0)"],
)
```

- **`sources`** : une variable désigne une table source, remplacée par son nom qualifié
  cité ;
- **`fragments`** : morceaux de SQL générés par le projet (listes de colonnes, prédicats),
  insérés tels quels ;
- **`optional_sources`** : si une source facultative est absente de la session, elle est
  remplacée par une **table vide typée** (`empty_table_sql`), pour que les tables qui la
  lisent soient tout de même publiées (libellés à `NULL`, par exemple). Une source non
  listée est obligatoire : son absence fait échouer la publication, qui est annulée ;
- **`prelude`** : instructions exécutées dans la même session avant la transaction
  (macros de session lues par les gabarits).

Le contexte peut aussi être une fonction sans argument : une erreur de génération d'un
fragment devient alors un échec de publication plutôt qu'une exception.

## Datasets au contrat

Un dataset au contrat est un schéma du catalogue de service à trois tables, écrites par
`dt-ducklake-manager` :

| Table | Contenu |
|---|---|
| `fact_table` | les lignes du dataset, triées et regroupées par la clé primaire |
| `metadata` | une ligne par colonne : libellé, type SQL, unité, format d'affichage, famille, agrégation par défaut, hiérarchie (`parent_name`), colonne de libellé (`label_for`) |
| `dataset_metadata` | libellé, description, source, clé primaire, date de mise à jour (`updated_at`) |

Les datasets se déclarent sous `DATASETS`, à côté des tables plates, qui ne changent pas :

```yaml
serving:
  DATASETS:
    scores_by_region:
      SQL: >-
        SELECT s.region, r.label_en AS region_label, s.item, s.score
        FROM $scores s LEFT JOIN $labels r ON r.code = s.region
      PRIMARY_KEY: [region, item]
      LABEL: Scores by region
      DESCRIPTION: Latest score of each item, by region.
      SOURCE_LABEL: Example pipeline
      COLUMNS:
        region: {LABEL: Region}
        region_label: {LABEL: Region name, LABEL_FOR: region}
        item: {LABEL: Item, CATEGORICAL: true}
        score: {LABEL: Score, TYPE: DOUBLE, FORMAT: "0.00", AGGREGATION: AVG}
```

- `SQL` (gabarit, mêmes variables que les tables) ou `SOURCE` (nom d'une table plate publiée
  dans la même transaction), l'un ou l'autre ;
- `COLUMNS` liste **toutes** les colonnes produites : une colonne en trop, en
  moins ou d'un autre type que `TYPE` fait échouer la publication ;
- `PARENT` (hiérarchie), `LABEL_FOR` (colonne de libellé d'un code), `UNIT`, `FORMAT`,
  `FAMILY`, `DESCRIPTION`, `AGGREGATION` (`SUM`, `AVG`, `MIN`, `MAX`, `COUNT`, `MEDIAN`,
  `MODE`) et `CATEGORICAL` remplissent `metadata`.

`kedro <namespace> config-check` contrôle les déclarations sans rien exécuter : clés connues,
clé primaire et cibles de `PARENT` ou `LABEL_FOR` parmi les colonnes, hiérarchie sans cycle,
nom distinct du schéma de service et des tables plates.

**Atomicité.** Les datasets s'écrivent dans la transaction des tables plates, après elles.
Avant le `COMMIT`, chaque dataset est relu par l'audit de `dt-ducklake-manager` (clé primaire
unique, métadonnées complètes, un seul libellé par code) : une anomalie annule toute la
publication. Un lecteur ne voit donc jamais un dataset à moitié publié, et `updated_at`
n'avance qu'après un succès. L'étape journalise `serving/datasets/<nom>/rows`, `…/seconds` et
`…/columns`.

## Métriques et qualité

L'étape journalise, par table, `serving/<table>/rows`, `…/seconds` et `…/files`, puis
`serving/mode_full`, `serving/missing_sources` et `serving/n_failures`. Les
`quality_queries` (nom → requête scalaire, `$serving` désignant le schéma de service)
s'évaluent sur l'état validé et donnent `serving/<nom>` ; leur échec n'est qu'un
avertissement. Un échec ne lève pas : l'étape renvoie un `StepResult` en échec, et
l'appelant décide (`raise_if_failed`) après publication du [rapport de run](run-report.md).

## Voir aussi

- [Maintenance](maintenance.md)
- [Fraîcheur](freshness.md)
- [Rapport de run](run-report.md)
- [Exposer ses résultats](../guides/expose-results.md)
- [Ajouter un frontend](../guides/add-frontend.md)
- [Contrat de plateforme](../platform-contract.md)
- [Référence : serving](../reference/serving.md)
- [Référence : steps](../reference/steps.md)
