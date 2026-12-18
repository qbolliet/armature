# Mettre à jour un projet

Un projet généré par le template suit ses évolutions par `copier update` : copier rejoue la
différence entre la version du template qui a généré le projet (`_commit` de
`.copier-answers.yml`) et la nouvelle, par-dessus les modifications du projet.

## Mettre à jour

Sur un arbre de travail propre (tout commité) :

```bash
copier update --trust                     # dernière version publiée du template
copier update --trust --vcs-ref v0.2.0    # version précise
```

Les questions déjà répondues ne sont pas reposées (`--defaults`) ; une nouvelle question l'est,
avec son défaut. Pour changer une réponse : `copier update --trust --data serving_reader=true`.

La question `use_statflows_downloads` s'appelle `downloads` depuis la version 0.3 : la mise à jour
reprend l'ancienne réponse, et un projet existant garde DuckLake (`storage: ducklake`).

### Depuis la version 0.3

La version 0.4 remplace le fragment de dépôt plateforme par une déclaration au contrat de
projet, copiée sans modification. `copier update` :

- supprime `deploy/platform/{application,databases,roles,external-secrets,values-cloud}.yaml`
  et ajoute `deploy/platform/project.yaml` et `deploy/platform/values/cloud.yaml` ;
- lit le bucket et le point d'accès S3 dans les pods (`S3_BUCKET`, `AWS_S3_ENDPOINT` des
  valeurs du chart, résolveur `<namespace>.env` de `config/base`), avec les réponses du template
  pour défaut ;
- retire de `extraSecretEnvFrom` le secret `<préfixe>-api-credentials`, inutile aux fournisseurs
  sans clé : un projet qui en a besoin le remet, et le déclare dans `project.yaml` ;
- pose les nouvelles questions `s3_endpoint` (défaut `s3.example.org`, à remplacer par le point
  d'accès du projet) et `api_exposure` (non) ;
- ajoute `platform-fragment: deploy/platform` à la CI.

Un projet qui avait adapté les anciens manifestes reporte ses changements dans `project.yaml`
(`uv run armature platform check` le contrôle), puis recopie `deploy/platform/` dans le dépôt
plateforme. La déclaration ne change ni les empreintes ni les registres : aucune unité n'est
recalculée.

## Conflits

Un fichier modifié par le projet **et** par le template au même endroit reçoit des marqueurs de
conflit :

```text
<<<<<<< before updating
# Exploitation du projet
=======
# Exploitation du backend
>>>>>>> after updating
```

Résoudre chaque fichier (`git diff`, `grep -rn "<<<<<<<"`), puis commiter. Un fichier que le
projet n'a pas modifié est mis à jour sans conflit. `--conflict rej` écrit plutôt les parties
refusées dans des fichiers `.rej`.

## Régénérer les fichiers rendus

Les fichiers produits par le projet ne viennent pas du template ; après la mise à jour :

```bash
uv lock && uv sync --all-extras
uv run kedro <namespace> render-argo
uv run armature chart sync helm/<projet>-pipeline
uv run kedro <namespace> methodology check
uv run pytest
```

Une nouvelle version d'`armature` change aussi `armature_version` : dépendance du paquet, tag
des workflows réutilisables et version du chart bibliothèque dans `Chart.yaml`.

## Ce qui ne passe pas par `copier update`

Le chart bibliothèque, les pages génériques du site et les commandes vivent dans le paquet : ils
suivent la version d'`armature` installée, sans toucher aux fichiers du projet.

## Voir aussi

- [Créer un projet](create-project.md)
- [CI réutilisable](reusable-workflows.md)
