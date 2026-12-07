# Projet d'exemple

Cet emplacement accueillera le site rendu du projet d'exemple généré par le template
d'`armature` : un pipeline hors ligne de prévision jouet (séries simulées, modèle naïf par
série, prévision, publication dans un catalogue de service) qui exerce la fraîcheur, le verrou
méthodologique, le rapport de run, le rendu Argo, le chart backend et la maintenance sans
accès réseau.

Le site d'un projet combine ses propres pages (accueil, méthodologie, exploitation) et les pages
génériques injectées par le plugin mkdocs `armature` à la construction (pipeline interactif
kedro-viz, référence de la configuration par environnement). Voir
[Intégrer armature dans un projet Kedro](../guides/kedro-integration.md#6-site-de-documentation).

!!! info "En attente"
    Le template de projet et l'exemple arrivent dans une prochaine version d'`armature`. En
    attendant, le chart d'exemple du dépôt (`helm/tests/example`) montre la forme du chart
    backend d'un projet.
