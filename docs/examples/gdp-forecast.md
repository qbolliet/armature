# Exemple : prévision du PIB et des finances publiques

Cette page montre comment le projet généré par le template devient un projet réel : prévision
en pseudo-temps réel du PIB et de soldes de finances publiques, à partir de séries Eurostat et
OCDE, publiée par millésime et lue par un tableau de bord de trajectoires. Elle ne décrit que ce
qui change par rapport au projet généré : le socle et la structure restent les mêmes. Aucun code
des bibliothèques citées n'entre dans `armature`.

## Séries : planificateur statflows

Le projet est généré avec `storage: ducklake` et `downloads: true`. Le planificateur
(`<paquet>/steps/downloads.py`) passe d'une liste de requêtes déclarées à des requêtes
construites par fournisseur :

| Source | Fournisseur statflows | Requêtes |
|---|---|---|
| comptes nationaux trimestriels (PIB, composantes) | `eurostat` | un dataflow, pays × agrégats × ajustements |
| finances publiques trimestrielles (solde, dette) | `eurostat` | un dataflow, pays × postes |
| perspectives et indicateurs avancés | `oecd` | un dataflow par agence, pays × indicateurs |

Le planificateur peut lire les listes de codes du fournisseur (client ouvert) pour découper une
requête par pays ; la clé de fragment du registre de téléchargement reste le dataflow, de sorte
que deux dataflows ne réécrivent jamais le même fragment. Une source par nœud de
téléchargement, chacun avec son schéma DuckLake (identifiant du dataflow nettoyé), sa
configuration `series.DOWNLOAD` et son contrôle `download/error_share`.

En environnement `test`, le faux client (`tests/fakes.py`) répond à ces requêtes avec des séries
simulées : le pipeline complet reste exécutable hors ligne.

## Prévisions : tsforecast en pseudo-temps réel

Le modèle naïf (`<paquet>/models/naive.py`) est remplacé par des modèles `tsforecast`, sous le
même verrou méthodologique (`METHODOLOGY_SOURCES` cite les modules des modèles et de leurs
transformations).

- **Pseudo-temps réel.** `PublicationDelayTransformer` ramène chaque variable à ce qui était
  publié à la date de prévision (décalage ou masque selon la variable) : une prévision faite le
  5 du mois n'utilise que les données disponibles le 5.
- **Évaluation.** `TSOutOfSampleSplit` découpe l'historique en plis hors échantillon (fenêtre
  croissante, écart entre apprentissage et test) ; l'erreur moyenne par horizon alimente les
  métriques `forecasts/holdout/*` et les contrôles du rapport de run.
- **Unité de fraîcheur : série × millésime.** Le millésime est la date de prévision (le mois
  ou le trimestre de l'exécution). Une unité est recalculée quand une donnée publiée avant la
  date de prévision a été révisée (filigrane amont = dernière modification dans le registre de
  téléchargement), quand les paramètres ou la révision du verrou changent, ou sur forçage.

## Publication par millésime

La table des prévisions garde toutes les origines (`ORIGIN`, millésime). Le catalogue de service
publie :

| Table | Contenu |
|---|---|
| `observations` | dernières valeurs publiées |
| `forecasts` | toutes les prévisions, par millésime et horizon |
| `latest_forecasts` | dernier millésime de chaque série |
| `trajectories` | prévisions successives d'une même période cible, d'un millésime à l'autre |

Les gabarits SQL de `serving.TABLES` suffisent : `$forecasts` et `$observations` désignent les
tables sources, attachées en lecture seule.

## Cadences mensuelle et trimestrielle

```yaml
# config/base/argo.yml
workflow:
  entry_points:
    monthly: {tag: cadence.monthly, schedule: "0 6 5 * *"}           # indicateurs mensuels
    quarterly: {tag: cadence.quarterly, schedule: "0 6 10 2,5,8,11 *"} # après les comptes trimestriels
```

Le téléchargement et la prévision des séries mensuelles portent `cadence.monthly` ; les comptes
trimestriels et les finances publiques `cadence.quarterly` ; la publication et la maintenance
les deux. Deux workflows ne publient jamais en même temps (mutex de publication).

## Tableau de bord de trajectoires

Le projet est généré avec `serving_reader: true` : `deploy/platform/project.yaml` déclare le
rôle `<préfixe>_reader`, en lecture seule sur le catalogue de service. Le tableau de bord (graphique
des trajectoires de prévision par millésime) est un **frontend ajouté par le projet** : son
propre chart, ou un frontend mutualisé de la plateforme, qui ne lit que les tables publiées.
Voir [Ajouter un frontend](../guides/add-frontend.md).

## Voir aussi

- [Créer un projet](../guides/create-project.md)
- [Fraîcheur](../concepts/freshness.md)
- [Publication de service](../concepts/serving.md)
- [Autres familles de pipelines](../guides/pipeline-families.md)
