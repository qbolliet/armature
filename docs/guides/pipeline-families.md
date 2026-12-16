# Autres familles de pipelines

Le projet généré est une prévision de séries. Le socle sert d'autres familles de pipelines sans
changement : seuls l'unité de fraîcheur, les contrôles du rapport de run, les cadences et le
périmètre du verrou méthodologique diffèrent.

## Apprentissage automatique : entraînement et scoring par lots

Un pipeline entraîne un modèle à partir d'un jeu d'apprentissage, puis score des lots.

| Aspect | Choix |
|---|---|
| Unité de fraîcheur | **entraînement** : le modèle (un par segment, s'il y en a) ; **scoring** : le lot (période ou partition) × version du modèle |
| Filigrane amont | entraînement : dernière modification du jeu d'apprentissage ; scoring : celle du lot et la version du modèle publiée |
| Empreinte | hyperparamètres, liste des variables, révision du verrou méthodologique |
| Modèles | kedro-mlflow : modèle journalisé dans le run de la tâche et enregistré au registre de modèles ; le scoring charge la version désignée |
| Machines | `machine_types` d'`argo.yml` : un type `gpu` (`num_gpu: 1`) pour l'entraînement, des types sans GPU pour le scoring |
| Cadences | entraînement mensuel ou à la demande, scoring quotidien ou horaire |

Contrôles du rapport de run (`tracking.CHECKS`) :

- entraînement : métrique de validation sous un seuil (erreur), écart à la version en service
  (alerte) ;
- scoring : lignes scorées > 0 (erreur), part de valeurs manquantes en entrée, dérive de la
  distribution des scores (alerte).

Le verrou méthodologique couvre les modules de préparation des variables et d'entraînement : un
`--bump` réentraîne chaque modèle ; un `--accept` déclare une réécriture sans effet.

## Règles métier

Un pipeline applique des règles déterministes (éligibilité, classement, contrôles de cohérence)
à des entités.

| Aspect | Choix |
|---|---|
| Unité de fraîcheur | l'entité (ou le dossier) |
| Filigrane amont | dernière modification des données de l'entité |
| Empreinte | paramètres des règles (seuils, barèmes) et révision du verrou |
| Verrou méthodologique | **modules des règles** : toute modification d'une règle est déclarée ; un `--bump` réévalue chaque entité |
| Cadences | quotidienne, ou alignée sur la publication des données sources |

Contrôles du rapport de run : entités évaluées > 0 (erreur), part d'entités en échec d'une
règle bloquante, variation de la part d'entités éligibles d'une exécution à l'autre (alerte).

Des règles appliquées à des fichiers, sans consultation en SQL, se passent de DuckLake
(`storage: none`, voir [Choisir ses briques](choose-bricks.md)). Avec DuckLake, la publication de
service expose le résultat par entité et l'historique des décisions ; un
frontend de consultation lit le catalogue de service avec le rôle `<préfixe>_reader`.

## Voir aussi

- [Fraîcheur](../concepts/freshness.md)
- [Rapport de run](../concepts/run-report.md)
- [Verrou méthodologique](../concepts/methodology-lock.md)
- [Ajouter une étape](add-step.md)
