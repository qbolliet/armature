# Registres de fraîcheur

Un pipeline de production tourne tous les jours (ou toutes les semaines) sur des données qui changent peu à peu. Recalculer tout à chaque passage serait coûteux, ne rien recalculer serait faux. Les **registres de fraîcheur** de `armature` répondent à une question unique : *quelles unités de travail faut-il (re)calculer, et pourquoi ?*

Le paquet `armature.freshness` ne connaît aucun domaine : le projet nomme ses unités, ses étapes et ses filtres de périmètre, `armature` fournit le mécanisme.

## Unités de travail

Une **unité** (`Unit`) est la plus petite maille que l'on sait recalculer indépendamment : une édition (`E2017`), un couple région × item, un contexte de synthèse… Elle est décrite par des dimensions nommées :

```python
from armature.freshness import Unit

unit = Unit.of(edition="E2017", region="north")
```

Chaque étape choisit sa maille. Elle doit être assez fine pour qu'un changement local ne recalcule pas tout, et assez grosse pour qu'un calcul ait un sens (un modèle ajusté sur une édition ne se recalcule pas à moitié).

## Fragments du registre

Le registre d'une étape (`FreshnessRegistry`) n'est pas un fichier unique mais un ensemble de **fragments** JSON, un par partition des unités. Le gabarit de chemin est fourni par le projet :

```python
registry = FreshnessRegistry(
    "project/state/scores/{edition}/{region}.json", bucket, "scores",
    shard_of=lambda unit: unit.get("region"),
)
```

Pourquoi fragmenter ?

- une exécution ne réécrit jamais un gros fichier : les fragments sont lus **paresseusement** et seuls ceux qui ont changé sont réécrits par `save()` ;
- deux pods travaillant sur des partitions disjointes ne s'écrasent pas mutuellement (un registre unique, relu puis réécrit en entier, perd des entrées : « dernier écrivain gagnant »).

Chaque entrée (`RegistryEntry`) consigne :

| Champ | Rôle |
|---|---|
| `last_computed` | instant UTC relevé **avant** le calcul : une mise à jour amont arrivée pendant le run n'est jamais manquée |
| `upstream_watermark` | instant amont pris en compte par le calcul |
| `fingerprints` | une empreinte par métrique ou méthode |
| `reason` | pourquoi l'unité a été calculée (lue par l'aval pour propager) |
| `pending_since` | snapshot d'un changement amont lu mais pas encore recalculé (voir [curseurs](cursors.md)) |

## Empreintes méthodologiques

`fingerprint(name, params)` est un condensé SHA-256 de 16 caractères hexadécimaux du nom et des **paramètres qui influencent les valeurs écrites** (pas des options de journalisation). Il est stable d'un run à l'autre, d'une plateforme à l'autre, quel que soit l'ordre des clés.

```python
>>> fingerprint("mean", {"window": 12})
'253466e0b250879e'
```

Changer un paramètre change l'empreinte, donc recalcule. En revanche **le code n'entre pas dans l'empreinte** : un commentaire modifié recalculerait tout. Une correction de formule se signale par le [verrou méthodologique](methodology-lock.md) ou par l'invalidation (plus bas).

Une métrique calculée dans plusieurs variantes (un sens, un niveau) a une clé qualifiée `nom/qualificatif` (`qualified_name`). Un nom simple désigne toutes ses variantes pour le forçage et l'invalidation (`name_matches`).

## Décider de ce qui est recalculé

`units_to_compute(planned, registry, upstream, requested, force, step=...)` renvoie, pour chaque unité périmée, un `UnitPlan(reason, names)`. Une unité reçoit **un seul plan**, la première raison applicable l'emportant :

```mermaid
flowchart TD
    A[Unité candidate] --> B{Absente du registre<br/>ou jamais terminée ?}
    B -- oui --> F1[first : tout recalculer]
    B -- non --> C{Dans le périmètre d'un forçage ?}
    C -- oui --> F2[forced]
    C -- non --> D{pending_since posé ?}
    D -- oui --> F3[pending : tout recalculer]
    D -- non --> E{Amont plus récent<br/>que le watermark ?}
    E -- oui --> F4[new_data : tout recalculer]
    E -- non --> G{Empreinte différente<br/>ou manquante ?}
    G -- oui --> F5[fingerprint : ces noms seulement]
    G -- non --> H[À jour : rien à faire]
```

Priorité : `first` > `forced` > `pending` > `new_data` > `fingerprint`. Seule la raison `fingerprint` restreint le calcul aux noms dont l'empreinte a changé ; les autres recalculent tous les noms demandés. La règle `new_data` est un prédicat remplaçable (`is_new_data`) : par défaut l'amont est plus récent que le watermark, mais une étape peut comparer des `UpstreamMark` (instant **et** snapshot).

La raison enregistrée est lue par l'étape aval : une unité amont recalculée pour `fingerprint` ou `forced` est traitée en aval comme un changement complet de son entrée, ce qui propage en cascade une modification méthodologique.

## Forçage ponctuel

Pour recalculer sans changement détecté (donnée amont corrigée à la main, vérification), on force via les **paramètres d'exécution** `runtime` :

| Paramètre | Effet |
|---|---|
| `FORCE_STEPS` | étapes à recalculer (`all` pour toutes) |
| `FORCE_METRICS` / `FORCE_METHODS` | noms à recalculer ; suffisent seuls à forcer les étapes qui les calculent |
| `FORCE_SCOPE.<FILTRE>` | restreint les unités forcées |

Les filtres de périmètre sont **déclarés par le projet** avec `ScopeFilter(name, dimensions, by_prefix=False)` : `armature` ne nomme aucune dimension. Un filtre sur une dimension absente de l'unité est ignoré. `by_prefix=True` permet de désigner une branche d'une codification hiérarchique (`"A1"` couvre `"A12"`).

```python
filters = (ScopeFilter("regions", ("region",)), ScopeFilter("editions", ("edition",)))
force = ForceSpec.from_runtime(params, scope_filters=filters)
```

```bash
kedro run --params runtime.FORCE_STEPS=scores,runtime.FORCE_SCOPE.EDITIONS=E2017
```

Les valeurs sont des chaînes séparées par `,` **ou** `;`. Sous `kedro run --params`, la virgule sépare déjà les paires : on écrit `runtime.FORCE_SCOPE.REGIONS=north;south`. Les variables d'environnement `FORCE_STEPS`, `FORCE_METRICS`, `FORCE_METHODS` et `FORCE_<FILTRE>` surchargent les paramètres dans `ForceSpec.from_runtime`, mais les nœuds Kedro lisent le forçage **dans les paramètres seulement** (`armature.kedro.nodes.force_spec`), jamais l'environnement. Un run forcé pose le tag MLflow `forced=<description>`.

!!! note "Un forçage est éphémère"
    Les empreintes enregistrées après un passage forcé sont les empreintes courantes : le passage suivant ne recalcule rien. Si le run forcé échoue, le forçage est perdu et doit être resoumis. Pour corriger durablement, préférer l'invalidation.

## Invalider des empreintes

Après correction d'une formule, on **supprime l'empreinte enregistrée** des noms concernés (`FreshnessRegistry.invalidate(names, scope)`). L'historique de l'unité (`last_computed`, watermark) est conservé ; le prochain run planifié trouve l'empreinte manquante et recalcule avec la raison `fingerprint`. Contrairement au forçage, l'invalidation est **persistée** : un run en échec laisse les unités invalides et le suivant les reprend.

Le projet l'expose avec `make_cli(namespace, invalidation=Invalidation(...))` :

```bash
kedro example invalidate-freshness --step scores --metrics mean --dry-run   # aperçu
kedro example invalidate-freshness --step scores --metrics mean --regions north
kedro example invalidate-freshness --step scores --reset-cursor             # relecture complète amont
```

`--dry-run` liste les unités sans écrire ; un nom ou un filtre invalide est refusé avant toute lecture. À ne pas lancer pendant que l'étape tourne : un pod qui a déjà chargé un fragment le réécrirait avec les anciennes empreintes, et l'invalidation serait perdue sans erreur. Pour une correction qui touche toutes les unités, le [verrou méthodologique](methodology-lock.md) est préférable ; l'invalidation reste l'outil du recalcul **restreint à un périmètre**.

## Idempotence

Relancer un pipeline sans changement ne recalcule rien. Cela repose sur trois règles :

- `last_computed` est relevé avant le calcul, et le registre n'avance que pour les unités effectivement écrites (voir [suivi d'exécution](tracking.md) pour l'ordre registres, rapport, échec) ;
- une étape ne s'arrête pas à sa première unité en échec : elle sauve ses registres, publie son rapport, puis lève l'échec ; les unités réussies sont acquises, les autres seront reprises ;
- une unité dont le calcul n'a jamais abouti (`last_computed` nul) est de nouveau `first`.

## Voir aussi

- [Curseurs DuckLake](cursors.md) : la raison `pending` et la lecture incrémentale.
- [Verrou méthodologique](methodology-lock.md) : propager une correction de code.
- [Suivi d'exécution](tracking.md) et [rapport de run](run-report.md).
- [Architecture](architecture.md)
- [Référence `freshness`](../reference/freshness.md) et [référence `cli`](../reference/cli.md)
