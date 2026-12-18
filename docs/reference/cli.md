# Console armature et plugin mkdocs

La console `armature` regroupe les commandes du socle qui ne dépendent d'aucun projet Kedro :

- `armature chart sync [--check] <chart>` recopie dans le chart backend d'un projet le script de
  pré-vol (`files/armature/preflight.py`) et le schéma de valeurs (`values.schema.json`) livrés
  avec le paquet ; `--check` échoue si une copie est absente ou périmée ;
- `armature docs build [-f mkdocs.yml] [--strict/--no-strict]` construit le site d'un projet avec
  le plugin mkdocs `armature`, qui injecte les pages générées ;
- `armature platform check [dossier]` contrôle la déclaration d'un projet à une plateforme
  (`deploy/platform` par défaut) : schéma du contrat de projet livré avec le paquet, variables
  d'instance, références croisées (voir
  [Déclarer le projet dans un dépôt plateforme](../guides/declare-platform.md)).

::: armature.cli

::: armature.docs_site.build

::: armature.docs_site.plugin

