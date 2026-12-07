# Ajouter un frontend

`armature` n'outille pas le frontend : il garantit seulement ce que le frontend lit. Ce guide
décrit le contrat et les deux façons de brancher un outil de restitution.

## Le contrat backend → frontend

- **Données** : les tables du catalogue de service, publiées en une transaction par l'étape
  `publish_serving` (voir [publication de service](../concepts/serving.md)). Un lecteur voit soit
  l'ancienne publication, soit la nouvelle, jamais un état intermédiaire.
- **Accès** : un rôle PostgreSQL `<préfixe>_reader` en lecture seule sur la base du catalogue de
  service, et des identifiants S3 en lecture sur le préfixe des données. Ils sont fournis par la
  plateforme (voir le [contrat plateforme](../platform-contract.md)), jamais par le chart
  backend.
- **Aucune référence croisée** : aucune ressource du frontend ne référence une ressource du
  backend, et inversement. Les deux se déploient, se mettent à jour et se suppriment séparément.

## Lire le catalogue de service

Un outil qui parle SQL lit le catalogue par DuckDB et l'extension `ducklake` :

```sql
INSTALL ducklake; LOAD ducklake;
ATTACH 'ducklake:postgres:dbname=example_serving host=… user=example_reader' AS serving
  (DATA_PATH 's3://example-bucket/example/serving/', READ_ONLY);
SELECT * FROM serving.dashboard.scores_by_region;
```

Le test `test_read_like_a_bi_tool` du dépôt `armature` reproduit la lecture d'un outil de
restitution (SQLAlchemy et duckdb-engine, catalogue attaché en lecture seule).

## Option 1 : chart frontend du projet

Le projet publie un second chart, applicatif, à côté du chart backend : l'outil de restitution
(par exemple Apache Superset, Metabase ou une API maison), sa configuration et l'import de ses
tableaux de bord. Le dépôt plateforme le déploie par sa propre Application ArgoCD. Les
identifiants du rôle `<préfixe>_reader` lui arrivent par un Secret de la plateforme.

Ce chart ne dépend pas de la bibliothèque `armature-pipeline` : son contenu est propre à l'outil
choisi.

## Option 2 : frontend mutualisé

Quand plusieurs projets partagent un même outil, la plateforme l'opère une seule fois. Chaque
projet n'apporte que ses objets : source de données pointant sur son catalogue de service avec
son rôle `<préfixe>_reader`, jeux de données et tableaux de bord, importés par un `Job` ou par
l'API de l'outil depuis le dépôt du projet.

## Choisir

| Critère | Chart du projet | Frontend mutualisé |
|---|---|---|
| Version de l'outil | choisie par le projet | commune |
| Exploitation | par projet | une seule fois |
| Isolation | complète | par rôle et par espace de l'outil |
| Pertinent quand | outil spécifique, ou projet seul | plusieurs projets, même outil |

## Voir aussi

- [Publication de service](../concepts/serving.md)
- [Architecture : backend, frontend, plateforme](../concepts/architecture.md)
