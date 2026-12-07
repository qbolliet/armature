# Curseurs de snapshots DuckLake

Les étapes aval d'un pipeline lisent des tables DuckLake alimentées par les étapes amont. Plutôt que de comparer des dates, elles s'appuient sur les **snapshots** de DuckLake : chaque écriture produit un snapshot numéroté, ce qui permet de demander « qu'est-ce qui a changé depuis le snapshot 41 ? ». Un **curseur** est la mémoire, côté consommateur, du dernier snapshot pris en compte.

## Qu'est-ce qu'un curseur ?

Un curseur est le watermark d'**une étape sur une table amont** `(catalogue, schéma)` : le snapshot jusqu'auquel l'étape a intégré les changements. Il appartient au consommateur, pas au producteur : une exécution sautée ou en échec ne perd rien, la lecture suivante couvre tous les snapshots écoulés depuis.

Les curseurs sont stockés dans un `FreshnessRegistry` (voir [registres de fraîcheur](freshness.md)), un fragment JSON par étape (`state/cursors/{step}.json`), une unité `(step, catalog, schema)` par curseur. Chaque entrée porte :

- `snapshot` : le snapshot atteint ;
- `fingerprint` : un condensé de **ce que l'étape lit** (schéma, colonnes clés, filtres), calculé par `cursor_fingerprint(schema, key_columns, **selection)`. Il ne couvre pas la méthodologie de l'étape, dont les empreintes sont tenues par unité.

La [maintenance](maintenance.md) lit ces curseurs (`oldest_cursors`) pour ne jamais expirer un snapshot dont un curseur a encore besoin.

## Lecture incrémentale

`StepCursors(registry, step)` expose la lecture. `read(...)` renvoie un `CursorRead` : les valeurs distinctes des colonnes clés des lignes insérées, modifiées ou supprimées depuis le curseur (`changed_keys`), le nombre de lignes touchées (`rows_changed`) et le snapshot jusqu'où l'on a lu (`target`).

L'étape fait ensuite correspondre ces clés à ses unités : seules les unités touchées sont recalculées. Une table de 10 millions de lignes dont deux éditions ont changé ne déclenche que deux calculs.

## Le protocole en deux phases

Le curseur ne doit avancer qu'une fois les changements **durablement consignés**, sinon un run interrompu les perdrait. D'où l'ordre :

```mermaid
sequenceDiagram
    participant E as Étape
    participant D as DuckLake
    participant R as Registre des unités
    participant C as Curseurs
    E->>D: pinned = current_snapshot(conn, alias)
    E->>C: read(..., until_snapshot=pinned)
    C-->>E: CursorRead (clés modifiées)
    E->>R: mark_pending(unités touchées) puis save()
    E->>C: advance(read) puis save()
    E->>D: lecture AT (VERSION => pinned)
    E->>R: calcul, entrée enregistrée sans pending
```

1. **Épingler** : `pinned = current_snapshot(conn, alias)`. Toutes les lectures du run se font à ce snapshot.
2. **Lire** les changements jusqu'à `pinned` et les projeter sur les unités.
3. **Marquer** les unités touchées `pending` (`mark_pending`) et **sauver le registre des unités**.
4. **Avancer** le curseur (`advance`) puis le sauver.
5. **Calculer** les unités `pending` en lisant `AT (VERSION => pinned)` ; une unité réussie est réenregistrée sans le drapeau.

Si le run échoue entre 4 et 5, ou si un budget de temps reporte des unités, le curseur a déjà avancé mais les unités restent `pending` : elles seront reprises. Rien n'est perdu et rien n'est lu deux fois pour rien. C'est le lien avec la fraîcheur : la raison `pending` se place juste après `forced` dans la décision de recalcul.

## Time travel

`time_travel(snapshot)` produit la clause `AT (VERSION => 12)` à placer après le nom de la table (ou son alias) :

```python
>>> time_travel(12), time_travel(None)
(' AT (VERSION => 12)', '')
```

Lire tous les calculs au snapshot épinglé garantit qu'un écrivain concurrent n'introduit pas, en cours de run, des lignes que le curseur n'a pas encore vues : ce qui est calculé correspond exactement à ce que le curseur déclare avoir lu.

## Replis : tout est touché

Quand les changements ne peuvent pas être connus, `CursorRead.fallback` est renseigné et **toutes** les unités sont considérées touchées (recalcul complet) :

| `fallback` | Cause |
|---|---|
| `absent` | pas de curseur (premier run, fichier perdu) |
| `fingerprint` | l'empreinte de lecture a changé, ou le curseur a été invalidé |
| `unavailable` | les snapshots suivant le curseur ont été expirés, ou le curseur est en avance sur le catalogue |

Le repli est volontairement sûr : mieux vaut recalculer trop que servir un résultat périmé.

## Invalider les curseurs

`StepCursors.invalidate()` remplace l'empreinte par une valeur que nulle lecture ne calcule (`invalidated`) ; le snapshot est conservé, de sorte que la maintenance continue de le respecter. Le prochain run retombe sur le repli `fingerprint` et relit toutes ses sources. En ligne de commande :

```bash
kedro example invalidate-freshness --step scores --reset-cursor
```

## Métriques

`CursorRead.metrics("cursor")` publie `cursor/<schéma>/rows_changed`, `keys_changed` et `fallback` (0 ou 1) : de quoi contrôler dans le [rapport de run](run-report.md) qu'un repli complet n'est pas devenu la norme.

## Voir aussi

- [Registres de fraîcheur](freshness.md)
- [Maintenance](maintenance.md) : expiration des snapshots bornée par les curseurs.
- [Rapport de run](run-report.md)
- [Architecture](architecture.md)
- [Référence `ducklake`](../reference/ducklake.md) et [référence `freshness`](../reference/freshness.md)
