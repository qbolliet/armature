# Référence de l'API

Les pages de cette section sont produites à partir des docstrings du code (en anglais) par
mkdocstrings. Elles suivent la version du paquet publiée avec ce site.

| Module | Rôle |
|---|---|
| [`armature.ducklake`](ducklake.md) | emplacements de schémas, connecteurs, poignées de tables, curseurs, opérations de maintenance |
| [`armature.freshness`](freshness.md) | registres de fraîcheur, empreintes, forçage ponctuel, décision de recalcul |
| [`armature.tracking`](tracking.md) | protocole de suivi, traqueurs, adaptateur MLflow, rapport de run et sa publication |
| [`armature.steps`](steps.md) | résultat d'étape, étapes génériques de maintenance, de téléchargement et de publication |
| [`armature.serving`](serving.md) | catalogue de service publié en une transaction |
| [`armature.kedro`](kedro.md) | réglages d'un projet, hooks, datasets, plomberie des nœuds, commandes `kedro <namespace>` |
| [`armature.deploy`](deploy.md) | données du DAG Argo et synchronisation des fichiers du chart |
| [`armature.methodology`](methodology.md) | verrou méthodologique |
| [`armature.parallel`](parallel.md) | parallélisme à l'intérieur d'un pod |
| [Console `armature`](cli.md) | `armature chart sync`, `armature docs build`, plugin mkdocs |

!!! note "Extras"
    Le cœur du paquet (DuckLake, fraîcheur, service, étapes, suivi, verrou, rendu Argo, console)
    s'importe sans extra. `armature.kedro.settings`, `armature.kedro.mlflow_hook` et
    `armature.kedro.mlflow_datasets` requièrent l'extra `mlflow` ; le plugin mkdocs requiert
    l'extra `docs`.
