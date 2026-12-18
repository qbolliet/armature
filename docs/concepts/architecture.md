# Architecture : backend, frontend, plateforme

Un projet de données mis en production se découpe en trois couches, qui n'évoluent ni au même
rythme ni sous la même responsabilité. `armature` n'outille que la première.

| Couche | Contenu | Où c'est décrit | Cycle de vie |
|---|---|---|---|
| **Backend d'un projet** | pipeline Kedro, `WorkflowTemplate` et `CronWorkflow` Argo, compte de service, contrôle de pré-vol | code du projet sur `armature` ; chart backend publié par le projet | à chaque version de l'image |
| **Frontend d'un projet** | outil de restitution (tableau de bord, API), sa configuration, son import | chart applicatif du projet, ou frontend mutualisé de la plateforme | rare |
| **Plateforme** | ArgoCD, PostgreSQL, serveur MLflow, contrôleur Argo Workflows, API de lecture ou frontend mutualisés éventuels | dépôt de déploiement (GitOps) | rare ; partagé par tous les projets |

```mermaid
flowchart TB
  subgraph code[Dépôts de code]
    A[armature<br/>paquet + chart bibliothèque<br/>+ workflows réutilisables]
    P[projet<br/>étapes, configuration,<br/>chart backend, chart frontend éventuel]
    M[paquets de domaine<br/>méthodologie]
  end
  subgraph art[Artefacts publiés]
    I[image du projet]
    CB[chart backend]
    CF[chart frontend]
  end
  subgraph pf[Dépôt plateforme]
    APP[Applications ArgoCD<br/>déclaration du projet copiée,<br/>tag d'image, valeurs d'instance]
    SV[services partagés<br/>PostgreSQL, MLflow, Argo Workflows]
  end
  P --> A
  P --> M
  P --> I & CB & CF
  APP -. référence .-> CB & CF & I
```

## Règle de dépendance

- `armature` n'importe **aucun** paquet de domaine ni aucun projet. Ce qu'un projet doit lui
  fournir (identité, sections du rapport, sources du verrou méthodologique, filtres de
  périmètre du forçage, attentes du catalogue, étapes invalidables, planificateurs de
  requêtes, fragments SQL de service) lui est **passé en argument** ou déclaré dans la
  configuration. La règle est vérifiée par import-linter dans la CI.
- Le **cœur** d'`armature` n'importe ni DuckLake ni statflows, qui sont des extras
  ([choisir ses briques](../guides/choose-bricks.md)) : un second contrat import-linter et un job
  de CI sans aucun extra le garantissent.
- Un paquet de méthodologie n'importe ni Kedro, ni MLflow, ni `armature` : il journalise ses
  métriques à travers un protocole structurel (`RunTracker`) que les traqueurs d'`armature`
  satisfont.
- Le projet importe `armature` et ses paquets de méthodologie ; rien ne l'importe.
- Le dépôt plateforme ne contient pas de code. Il ne référence que des **artefacts publiés**
  (charts OCI, tags d'image) et aucun dépôt de code ne le connaît : un projet expose seulement
  ce qu'il attend de la plateforme, dans une déclaration versionnée copiée telle quelle
  ([contrat plateforme](../platform-contract.md)). `armature` ne suppose aucun dépôt
  plateforme : le même chart s'installe par toute Application ArgoCD ou par Helm.

## Pourquoi le frontend n'est pas gabarisé

Le backend obéit à des invariants subtils (fraîcheur, idempotence, transactions, suivi jamais
bloquant) qu'un socle doit garantir à l'identique dans tous les projets. Le frontend, lui,
varie d'un projet à l'autre et a vocation à être mutualisé : figer un outil de restitution dans
le socle d'un squelette qui vise aussi l'apprentissage automatique ou les règles métier serait
une abstraction sans second utilisateur.

Le **contrat backend → frontend** se limite donc au catalogue de service : tables DuckLake des
schémas publiés, et datasets au contrat pour une API qui le suit, lus avec un rôle PostgreSQL
**en lecture seule** propre au projet (`<préfixe>_reader`) et des identifiants S3 en lecture.
Aucune ressource du frontend ne référence une ressource du backend. Voir
[publication de service](serving.md), [exposer ses résultats](../guides/expose-results.md) et
[ajouter un frontend](../guides/add-frontend.md).

## Pourquoi un dépôt plateforme séparé

Les services partagés (PostgreSQL, MLflow, contrôleur Argo Workflows) n'appartiennent à aucun
projet : les décrire dans l'un empêcherait les autres de les partager sans dépendre de lui. Un
dépôt de déploiement séparé est le modèle GitOps courant : droits distincts, historique des
déploiements lisible, retour arrière par `git revert`. **Déployer** une nouvelle version d'un
projet revient à modifier une ligne de ce dépôt (version du chart, tag d'image). ArgoCD
réconcilie l'état durable du cluster ; Argo Workflows reste le moteur qui **exécute** les lots.
ArgoCD ne relance pas un workflow en échec : c'est le rôle des tentatives d'Argo Workflows et
des contrôles du rapport de run.

## Paquet et template

Le code générique est un **paquet** versionné : une correction se propage en changeant un tag,
sans copies divergentes dans chaque projet. Le squelette des fichiers qu'un projet modifie
(réglages, configuration, Dockerfile, workflows appelants, chart mince, documentation) relève
d'un template de projet, distinct du paquet.

## Voir aussi

- [Contrat plateforme](../platform-contract.md)
- [Chart bibliothèque backend](library-chart.md)
- [Rendu Argo et cadences](argo-rendering.md)
- [Déployer par ArgoCD](../guides/deploy-argocd.md)
