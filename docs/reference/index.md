# Référence de l'API

Les pages de cette section sont produites à partir des docstrings du code (en anglais) par
mkdocstrings. Elles suivent la version du paquet publiée avec ce site.

| Module | Rôle |
|---|---|
| [`armature.ducklake`](ducklake.md) | (extra `ducklake`) emplacements de schémas, connecteurs, poignées de tables, curseurs, opérations de maintenance |
| [`armature.freshness`](freshness.md) | registres de fraîcheur et leur stockage JSON, empreintes, forçage ponctuel, décision de recalcul |
| [`armature.tracking`](tracking.md) | protocole de suivi, traqueurs, adaptateur MLflow, rapport de run et sa publication |
| [`armature.steps`](steps.md) | résultat d'étape ; étapes génériques de maintenance et de publication (extra `ducklake`), de téléchargement (extra `downloads`) |
| [`armature.serving`](serving.md) | (extra `ducklake`) catalogue de service publié en une transaction |
| [`armature.kedro`](kedro.md) | réglages d'un projet, hooks, datasets, plomberie des nœuds, commandes `kedro <namespace>` |
| [`armature.deploy`](deploy.md) | données du DAG Argo, synchronisation des fichiers du chart, pré-vol sans DuckLake |
| [`armature.methodology`](methodology.md) | verrou méthodologique |
| [`armature.parallel`](parallel.md) | parallélisme à l'intérieur d'un pod |
| [`armature.extras`, `armature.runtime`](extras.md) | erreur d'un extra manquant, identité de l'exécution |
| [Console `armature`](cli.md) | `armature chart sync`, `armature docs build`, plugin mkdocs |

!!! note "Extras"
    Le cœur du paquet (fraîcheur, suivi, verrou, rendu Argo, console, datasets des registres)
    fonctionne sans extra. Les tables, la publication de service et la maintenance requièrent
    `ducklake` ; `armature.steps.downloads` et `armature.kedro.client_dataset` requièrent
    `downloads` ; `armature.kedro.settings`, `armature.kedro.mlflow_hook` et
    `armature.kedro.mlflow_datasets` requièrent `mlflow` ; le plugin mkdocs requiert `docs`. Voir
    [Choisir ses briques](../guides/choose-bricks.md).
