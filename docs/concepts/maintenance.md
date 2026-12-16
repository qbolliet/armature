# Maintenance DuckLake

Un pipeline qui met à jour ses tables chaque jour laisse derrière lui de petits fichiers,
des fichiers de suppression et des snapshots. Sans entretien, les lectures se dégradent
et le stockage croît sans limite. `armature` fournit un nœud de maintenance qui garde les
catalogues rapides et leur stockage borné, **sans intervention humaine**.

!!! note "Extra `ducklake`"
    La maintenance n'existe qu'avec DuckLake. Un projet sans lui n'a pas de gestionnaire de fin :
    voir [Choisir ses briques](../guides/choose-bricks.md).

## Principe

Le nœud `maintain_ducklake` s'exécute comme **gestionnaire de fin** (`onExit`) du workflow
([Rendu Argo](argo-rendering.md)) : il tourne quelle que soit l'issue des autres tâches,
et jamais pendant une écriture du pipeline. Chaque opération est **non fatale** : un échec
est compté et journalisé, et un catalogue n'est en échec que si *toutes* les opérations
tentées sur lui ont échoué. Le nœud ne lève qu'après avoir publié son rapport de run.

```mermaid
flowchart TD
    N[maintain_ducklake] --> T[Tables écrites récemment]
    T --> F[Vidage de l'inlining] --> M[Fusion des fichiers] --> R[Réécriture des suppressions]
    N --> S[Expiration des snapshots] --> C[Nettoyage des fichiers]
    N --> B[VACUUM + sauvegarde PostgreSQL]
    N --> O[Fermeture des runs MLflow orphelins]
```

## Les opérations

Par table écrite dans les `ONLY_TABLES_WRITTEN_WITHIN_HOURS` dernières heures (d'après les
snapshots ; ceux que produit la maintenance elle-même ne comptent pas, sinon chaque passage
rendrait les tables « récentes ») :

1. **vidage de l'inlining** (`DATA_INLINING_ROW_LIMIT` non nul) : les petites écritures
   gardées dans le catalogue sont écrites en fichiers ;
2. **fusion des fichiers adjacents** ;
3. **réécriture des fichiers à beaucoup de lignes supprimées**, quand la part de lignes
   supprimées dépasse `DELETE_RATIO_THRESHOLD`, ou le jour désigné par `WEEKLY_DAY`.

Par catalogue :

4. **expiration des snapshots** plus vieux que `SNAPSHOT_RETENTION_DAYS`, **jamais au-delà
   du plus ancien curseur** d'une étape aval sur ce catalogue (voir
   [Curseurs](cursors.md)), dans la limite de `MAX_SNAPSHOT_RETENTION_DAYS`. Au-delà du
   plafond, l'étape concernée retombera sur un recalcul complet ; une alerte
   `cursor_retention` est levée dès 80 % du plafond ;
5. **nettoyage** des fichiers que plus aucun snapshot ne référence et des fichiers
   orphelins, après `CLEANUP_OLDER_THAN_DAYS` ;
6. **partitionnement**, posé une fois par table selon `PARTITIONS` (voir plus bas).

Les opérations sur la base PostgreSQL du catalogue ont lieu le jour désigné par
`WEEKLY_DAY` : `VACUUM (ANALYZE)`, puis, si `BACKUP.ENABLED`, une sauvegarde logique
(`pg_dump` compressé) vers le stockage objet, avec purge au-delà de `BACKUP.RETENTION`.
Une sauvegarde en échec est une métrique et une alerte `backup_failed`, jamais un échec du
nœud : les sauvegardes précédentes restent en place.

!!! note "`WEEKLY_DAY` est un paramètre, pas une cadence"
    `WEEKLY_DAY` (0 = lundi … 6 = dimanche, lu dans le fuseau `TIMEZONE`) désigne
    simplement le jour où s'exécutent les opérations lourdes ci-dessus. Le squelette n'impose
    aucune cadence de pipeline : le nœud lui-même passe à chaque workflow.

## Paramètres `maintenance`

| Clé | Rôle |
|---|---|
| `CATALOGS` | liste d'entrées `{catalog_alias, dbname, bucket, data_path, …}` à entretenir |
| `ONLY_TABLES_WRITTEN_WITHIN_HOURS` | fenêtre des tables « écrites récemment » |
| `DELETE_RATIO_THRESHOLD` | part de lignes supprimées déclenchant la réécriture |
| `WEEKLY_DAY`, `TIMEZONE` | jour des opérations lourdes et fuseau (défaut `Europe/Paris`) |
| `SNAPSHOT_RETENTION_DAYS`, `MAX_SNAPSHOT_RETENTION_DAYS` | rétention et plafond |
| `CLEANUP_OLDER_THAN_DAYS` | âge minimal des fichiers supprimés |
| `MAX_FILES_PER_TABLE` | seuil d'alerte sur le nombre de fichiers après maintenance |
| `DATA_INLINING_ROW_LIMIT` | active le vidage de l'inlining |
| `PARTITIONS` | `<catalogue>.<schéma>` (jokers autorisés) → colonnes de partition |
| `BACKUP` | `ENABLED`, `WEEKLY_DAY`, `PATH_TEMPLATE` (`{dbname}`, `{date}`), `RETENTION` |
| `STALE_RUNS` | `ENABLED`, `MIN_AGE_MINUTES` : fermeture des runs orphelins |

```yaml
maintenance:
  CATALOGS:
    - {catalog_alias: results, dbname: results, bucket: example-bucket, data_path: example/datasets/results/}
  ONLY_TABLES_WRITTEN_WITHIN_HOURS: 24
  DELETE_RATIO_THRESHOLD: 0.1
  WEEKLY_DAY: 6
  SNAPSHOT_RETENTION_DAYS: 7
  MAX_SNAPSHOT_RETENTION_DAYS: 35
  CLEANUP_OLDER_THAN_DAYS: 7
  PARTITIONS: {"results.scores_*": [year]}
```

## Partitionnement

Le partitionnement est **idempotent** : il n'est posé que sur une table qui ne l'a pas
déjà, et seulement si les colonnes existent (sinon un avertissement est journalisé). Il ne
vaut que pour les écritures suivantes : une table qui contient déjà des fichiers les garde
en l'état, et la commande de réécriture manuelle est journalisée.

## Runs MLflow orphelins

Quand le nœud s'exécute, toutes les autres tâches du workflow sont terminées : un run du
workflow encore `RUNNING` appartient à un pod tué (mémoire, délai). Si
`maintenance.STALE_RUNS.ENABLED` (vrai par défaut), il est passé en `FAILED` avec la
description `tracking.STALE_RUNS.DESCRIPTION`, dans les expériences
`tracking.STALE_RUNS.EXPERIMENTS`, le run de la maintenance étant exclu. La fermeture vient
**en dernier**, pour qu'une maintenance en échec ne laisse pas d'orphelins. Métrique :
`mlflow/stale_runs_closed` (voir [Suivi](tracking.md)).

## Brancher le nœud

Le projet l'ajoute à son registre de pipelines et fournit ce que lui seul connaît :

```python
from armature.kedro.pipelines.maintenance import create_pipeline

maintenance = create_pipeline(
    sections=sections,                           # registre des sections du rapport
    tags=["experiment.example-00-ops", "mutex.example-maintenance"],
    machine_type="small",
)
```

Le tag `onexit` est ajouté d'office. Les entrées sont `ducklake.catalogs`, `state.cursors`
(lecture seule), `params:maintenance` et `params:tracking`. Le mutex évite que deux
maintenances tournent en même temps sur les mêmes catalogues.

## Écritures sans compaction à la volée

Pour que la maintenance reste le seul endroit où l'on compacte, les écritures posent
`compact_after_update=False` partout (valeur par défaut des écritures, des mises à jour
tamponnées et de `COMPACT_AFTER_UPDATE` dans la configuration de téléchargement). Une
compaction à chaque commit multiplierait les snapshots sans bénéfice.

## Idempotence et observabilité

Relancer la maintenance est sans danger : fusion, expiration et nettoyage sont sans effet
sur un catalogue déjà entretenu, et le partitionnement ne se repose pas. Avant et après,
le nœud relève par schéma les fichiers, leur taille moyenne, les fichiers de suppression,
les lignes supprimées et le nombre de snapshots (`ducklake/<catalogue>/…`), et publie une
table `maintenance` dans le [rapport de run](run-report.md).

## Voir aussi

- [Rendu Argo et cadences](argo-rendering.md)
- [Curseurs](cursors.md)
- [Fraîcheur](freshness.md)
- [Suivi MLflow](tracking.md)
- [Rapport de run](run-report.md)
- [Référence : ducklake](../reference/ducklake.md)
- [Référence : steps](../reference/steps.md)
