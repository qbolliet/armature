# Ajouter une étape

Une **étape** est une fonction du projet qui calcule des unités de travail (une région, une
édition, un couple série × millésime…) et écrit leurs résultats dans DuckLake. Le **nœud**
Kedro qui l'appelle est une enveloppe mince : il décide ce qui est périmé, appelle l'étape,
enregistre la fraîcheur, publie le rapport du run, puis lève l'échec éventuel. Ce guide déroule
ces étapes sur un exemple neutre, `score_regions`.

## 1. Déclarer les datasets

```yaml
# conf/base/catalog.yml
model.scores:
  type: armature.kedro.datasets.DuckLakeTableDataset
  credentials: ducklake
  location: {dbname: models, catalog_alias: models, schema: scores,
             bucket: example-bucket, data_path: example/datasets/models/}

model.scores.freshness:
  type: armature.kedro.datasets.FreshnessRegistryDataset
  path_template: example/state/scores/{region}.json
  step: scores
  bucket: example-bucket
  credentials: s3
```

Le registre est **fragmenté** : un fichier JSON par valeur des champs du gabarit. Deux pods qui
travaillent sur des fragments disjoints ne s'écrasent jamais.

## 2. Écrire la fonction d'étape

La fonction ne connaît ni Kedro ni MLflow : elle reçoit ses entrées, le plan des unités et un
traqueur (protocole `RunTracker`), et renvoie un `StepResult`.

```python
from armature.freshness import RegistryEntry, utc_now
from armature.steps.result import StepResult


def score_regions(features, plans, table, registry, tracker=None):
    succeeded, failures = 0, {}
    for unit, plan in plans.items():
        started = utc_now()  # capturé AVANT le calcul : une écriture concurrente n'est pas perdue
        try:
            scores = compute_scores(features, unit["region"])
            table.upsert(scores, ["region"])
        except Exception as exc:  # une unité en échec n'arrête pas les autres
            failures[unit.label()] = str(exc)
            continue
        registry.upsert(RegistryEntry(unit, started, fingerprints=plan.fingerprints, reason=plan.reason))
        succeeded += 1
    return StepResult("scores", len(plans), succeeded, failures=failures,
                      metrics={"scores/units/n_total": len(plans)})
```

Les noms exacts (`label`, champs du plan) sont dans la [référence](../reference/freshness.md).
Trois règles valent pour toute étape :

- **l'écriture est idempotente** : `upsert` sur la clé naturelle, jamais d'ajout aveugle ;
- **la fraîcheur n'avance que pour les unités écrites**, avec l'instant capturé avant le calcul ;
- **une unité en échec n'interrompt pas l'étape** : l'échec est collecté, puis levé à la fin par
  le nœud.

## 3. Écrire le nœud

```python
from armature.freshness import Unit, fingerprint, units_to_compute
from armature.kedro.nodes import finish_step, force_spec, node_reporting

from example.reporting import SECTIONS  # sections du rapport déclarées par le projet


def score_regions_node(features, table, registry, model, runtime, tracking):
    reporting = node_reporting("score_regions", tracking, sections=SECTIONS)
    planned = [Unit.of(region=region) for region in model["REGIONS"]]
    requested = {"score": fingerprint("score", model["SCORE"])}
    plans = units_to_compute(planned, registry, {}, requested, force_spec(runtime), step="scores")
    result = score_regions(features, plans, table, registry, tracker=reporting.step_tracker)
    return finish_step(result, registry, outputs={"table": table}, reporting=reporting)
```

`finish_step` impose l'ordre commun à toutes les étapes : registres sauvegardés d'abord,
rapport publié ensuite, échec levé en dernier. Un run en échec porte donc aussi son rapport.

## 4. Déclarer le nœud

```python
from argo_kedro.pipeline import Node

Node(
    score_regions_node,
    ["model.features", "model.scores", "model.scores.freshness",
     "params:model", "params:runtime", "params:tracking"],
    {"table": "model.scores", "metrics": "mlflow.metrics.score_regions",
     "artifacts": "mlflow.artifacts.score_regions"},
    name="score_regions",
    tags=["experiment.example-02-model", "cadence.daily"],
)
```

Les tags portent les déclarations du projet : expérience MLflow (`experiment.<nom>`), point
d'entrée planifié (tag libre, voir [ajouter une cadence](add-cadence.md)), mutex
(`mutex.<nom>`). Le type de machine est un attribut `machine_type` du nœud argo-kedro.

## 5. Contrôles du rapport

```yaml
# conf/base/parameters_tracking.yml
tracking:
  CHECKS:
    score_regions:
      - {metric: scores/units/n_total, op: ">", threshold: 0, label: Unités calculées}
```

Voir [rapport de run](../concepts/run-report.md).

## 6. Tester

- une fonction d'étape se teste sans Kedro, avec un `CapturingTracker` et une table DuckLake
  sur fichiers (catalogue local) ;
- le nœud se teste avec un registre local (`FreshnessRegistry` sans bucket) ;
- `kedro example render-argo --check` vérifie que le DAG rendu dans le chart suit le
  nouveau nœud.

## Voir aussi

- [Fraîcheur](../concepts/freshness.md)
- [Suivi jamais bloquant](../concepts/tracking.md)
- [Verrou méthodologique](../concepts/methodology-lock.md)
