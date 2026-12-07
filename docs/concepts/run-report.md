# Rapport de run MLflow

Un pipeline qui « se termine sans erreur » n'est pas forcément un pipeline qui a bien travaillé : zéro ligne écrite, une région manquante ou un score aberrant passent inaperçus. Chaque nœud Kedro publie donc, dans son run MLflow, un **rapport** qui répond d'un coup d'œil à « ce run s'est-il bien passé ? ». Le moteur (`armature.tracking.report`) est pur : ni MLflow, ni fichier, ni Kedro. La publication (`armature.tracking.publish`) est séparée et ne lève jamais d'exception.

## Ce que contient un run

L'interface d'un run MLflow a des onglets fixes ; chacun reçoit un rôle :

| Onglet | Alimenté par |
|---|---|
| Overview | description Markdown (tag `mlflow.note.content`), tags `health`, `node`, `workflow_id`, `checks_failed` |
| Métriques | toutes les métriques, regroupées par préfixe `/` ; `checks/*` et `run/*` |
| Artefacts | `report/report.html`, `report/summary.md`, `report/checks.csv`, `failures.csv`, `tables/*.csv` |

## Contrôles déclaratifs

Les seuils qui qualifient un run sont des **paramètres**, pas du code : le bloc `tracking` de la configuration du projet.

```yaml
tracking:
  CHECKS:
    "fit_*":
      - {metric: model/r_squared, op: ">=", threshold: 0.5, severity: warning, label: "R² du modèle"}
    "score_regions":
      - {metric: scores/rows, op: ">", threshold: 0, severity: error, label: "Scores écrits"}
  REPORT:
    HTML: true
    PLOTLY_JS: inline
    MAX_DESCRIPTION_CHARS: 7500
    MAX_TABLE_ROWS: 50
    MAX_FAILURES_LISTED: 20
  LINKS:
    ARGO_WORKFLOW: "https://argo.example.org/workflows/{workflow_id}"
```

- **Opérateurs** : `<`, `<=`, `>`, `>=`, `==`, `!=`. Le contrôle *passe* quand `valeur <op> seuil` est vrai.
- **Jokers** : les clés de `CHECKS` sont des noms de nœuds, avec jokers `*` (`fnmatch`). Toutes les clés qui correspondent contribuent (`checks_for_node`), ce qui permet de factoriser (`fit_*`) tout en ciblant un nœud.
- **Sévérité** : `warning` ou `error` : ce qu'un contrôle en échec coûte au verdict. Un opérateur ou une sévérité inconnus lèvent une `ValueError` à la construction.
- **Contrôles implicites**, sur tout nœud sans configuration : « aucune unité en échec » (`error`) et « toutes les unités prévues traitées » (`warning`, par exemple un budget de temps épuisé).
- Une métrique **absente** (ou non finie) donne un contrôle `skipped`, sans effet sur le verdict.

## Verdict et tag `health`

`health(results)` agrège les résultats : `failed` si un contrôle de sévérité `error` échoue, sinon `warning` si un contrôle `warning` échoue, sinon `ok`. Le verdict est posé en tag `health` : la liste des runs filtrée par `tags.workflow_id` et lue avec la colonne `health` donne l'état d'une exécution complète. Les métriques `checks/n_passed`, `checks/n_warnings`, `checks/n_failed`, `checks/n_skipped` permettent de suivre les contrôles dans le temps.

## Description Markdown et rapport HTML

La **description** du run (onglet Overview) commence par un titre de verdict (`### ✅ fit_model — ok`), puis la ligne d'exécution (workflow, environnement, image, durée, liens), les unités prévues/réussies/en échec, les contrôles, les chiffres clés et la liste des échecs. Elle est tronquée à `REPORT.MAX_DESCRIPTION_CHARS` avec un renvoi vers `report/summary.md`, qui contient la version complète.

Le **rapport HTML** (`report/report.html`, désactivable par `REPORT.HTML: false`) est autonome : une page unique avec contrôles, sections, figures Plotly et tables. `PLOTLY_JS` vaut `inline` (plotly.js embarqué, une seule copie par rapport) ou `cdn` (chargé depuis un CDN, page plus légère). Chaque figure a son équivalent tabulaire, pour rester lisible sans rendu graphique.

## Sections fournies par le projet

`armature` ne sait pas ce qui mérite d'être montré pour une étape donnée. Le projet le déclare une fois dans un `SectionsRegistry`, qui associe le nom d'une étape (`StepResult.step`) à deux constructeurs facultatifs :

```python
from armature.tracking import SectionsRegistry
from armature.tracking.report import Section

def scores_figures(metrics):
    return [f"{metrics['scores/rows']:.0f} lignes écrites"]

def scores_sections(metrics, artifacts):
    return [Section("Distribution des scores", tables={"Quantiles": artifacts["quantiles"]})]

SECTIONS = SectionsRegistry({"scores": (scores_figures, scores_sections)})
```

- `key_figures(metrics) -> list[str]` : les chiffres clés de la description ;
- `sections(metrics, artifacts) -> list[Section]` : les sections du rapport HTML.

Le registre est **immuable et passé explicitement** à `node_reporting(...)` : pas de registre global, donc deux projets (ou deux tests) ne partagent aucun état. Une étape absente du registre n'a ni chiffres clés ni sections, mais garde ses contrôles.

## Unités, échecs et runs inactifs

Un nœud qui calcule plusieurs unités (une édition, un contexte) les journalise dans **un seul run** (voir [suivi d'exécution](tracking.md)). `build_node_report` évalue alors les contrôles configurés sur les métriques de **chaque unité** (libellé `« <contrôle> — E2017 »`), les contrôles implicites sur le nœud, et retient le pire résultat comme verdict. Chiffres clés, sections et tables de chaque unité sont préfixés par son libellé.

Les unités en échec sont listées (au plus `MAX_FAILURES_LISTED`) et exportées dans `failures.csv`. Un échec *toléré* (compté en échec mais absent de `failures`, par exemple une part de requêtes en erreur sous le seuil accepté) est traité et ne compte pas comme « non traité ».

Un run qui n'avait **rien à recalculer** (tout est à jour) publie quand même un rapport, avec les seuls contrôles implicites et le chiffre clé « rien à recalculer » : un contrôle configuré signalerait à tort l'absence de calcul comme un défaut.

Quand le nœud échoue avant d'avoir publié son rapport (exception imprévue), le hook d'erreur publie une **description réduite** (`failure_markdown`) : `❌ <nœud> — échec`, type et message de l'exception (tronqué), dernière étape atteinte, liens, et `health=failed`.

## Voir aussi

- [Suivi d'exécution](tracking.md) : trackers, hooks, runs par nœud et par unité.
- [Registres de fraîcheur](freshness.md) : les unités et leur raison de calcul.
- [Rendu Argo](argo-rendering.md) : le contexte du workflow injecté dans la description.
- [Architecture](architecture.md)
- [Référence `tracking`](../reference/tracking.md) et [référence `steps`](../reference/steps.md)
