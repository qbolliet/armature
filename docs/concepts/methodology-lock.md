# Verrou méthodologique

Les [empreintes de fraîcheur](freshness.md) digèrent les **paramètres** de chaque nom méthodologique (une métrique, une méthode, une étape), pas son **code** : y inclure le source ferait recalculer tout le pipeline au moindre commentaire. Mais une correction de formule doit bien recalculer ce qu'elle a changé. Plutôt que de compter sur quelqu'un pour invalider les registres en production, le **verrou méthodologique** force une décision explicite **au commit**, contrôlée par la CI.

## Principe

1. Le projet déclare, pour chaque nom méthodologique, le code dont ses valeurs dépendent.
2. Un fichier de verrou versionné enregistre, par nom, une empreinte de ce code et un numéro de `revision`.
3. Le test de CI du projet échoue dès qu'une empreinte ne correspond plus.
4. Le développeur tranche, nom par nom : les valeurs changent (`--bump`) ou non (`--accept`).
5. La `revision` entre dans l'empreinte de fraîcheur : après un `--bump`, la prochaine passe planifiée recalcule le nom partout.

Aucune action en production : la décision est dans le commit.

## Déclarer les sources

Le mécanisme est dans `armature.methodology`, les déclarations appartiennent au projet. Elles sont regroupées dans un `MethodologyLock` :

```python
from pathlib import Path
from armature.methodology import MethodologyLock

LOCK = MethodologyLock(
    path=Path("example/methodology.lock"),
    sources={
        "fit_model":    ("example_methods.fit",),                    # un module entier
        "score_regions": ("example_methods.scoring::score_regions",  # un objet du module
                          "example_methods.utils::normalise"),
    },
    command="kedro example methodology",
)
```

Une source est un **nom de module** `paquet.module`, éventuellement suivi de `::Objet` (classe ou fonction, noms imbriqués `Classe.methode` acceptés). Elle est résolue par `importlib` : elle peut vivre dans n'importe quel paquet installé, pas seulement dans le dépôt du projet, ce qui permet de verrouiller le code d'un paquet de méthodologie externe. Le module est localisé et son source lu, **sans être exécuté**.

## Empreinte d'AST

`source_hash(spec)` condense l'**arbre syntaxique normalisé** du module ou de l'objet : docstrings retirées, attributs de position ignorés. Commentaires, lignes vides, mise en forme et docstrings ne changent donc pas l'empreinte ; tout changement de code, si. `code_hash(nom, sources)` combine les empreintes de toutes les sources du nom, en y incluant les spécifications elles-mêmes : renommer une source change aussi l'empreinte.

!!! note "Une décision, pas un recalcul automatique"
    Hacher le source ne recalcule rien à lui seul : cela force seulement à trancher. Une refactorisation sans effet sur les valeurs se déclare par `--accept`, sans recalcul.

## La `revision` dans les empreintes

`revised(nom, params, lock)` ajoute `methodology_revision` aux paramètres de l'empreinte **seulement si la révision est strictement positive**. Ainsi, introduire le verrou sur un pipeline existant (révision 0) ne change aucune empreinte et ne recalcule rien ; seul un `--bump` rend un nom périmé. Avec `LOCK.revised("fit_model", params)`, le projet construit l'empreinte passée à `units_to_compute`.

## Décider : `--bump` ou `--accept`

```bash
kedro example methodology check                          # code 1 si le verrou est périmé
kedro example methodology lock --bump fit_model          # les valeurs changent : revision + 1
kedro example methodology lock --accept score_regions    # aucune valeur ne change : empreinte seule
```

| Raison (`stale_names`) | Sens | Action |
|---|---|---|
| `changed` | le code d'un nom déclaré a changé | `--bump` ou `--accept`, obligatoire |
| `new` | nom déclaré absent du verrou | `lock` : ajouté en révision 0 |
| `removed` | nom du verrou plus déclaré | `lock` : supprimé |

`lock` **refuse** de laisser un nom `changed` non tranché, et un nom ne peut être à la fois `--bump` et `--accept`. Le fichier est écrit trié, avec un en-tête qui rappelle de ne pas l'éditer à la main. Pour chaque nom il garde `revision`, `code_hash` et `sources`.

La commande `kedro <namespace> methodology {check, lock}` n'existe que si le projet a passé son `MethodologyLock` à `make_cli(namespace, lock=LOCK)` ; elle est un simple relais de `armature.methodology.main`.

## Test de CI du projet

Le projet teste que son verrou est à jour :

```python
def test_methodology_lock_is_up_to_date():
    stale = LOCK.stale()
    assert not stale, LOCK.message(stale)
```

Le message d'échec indique les noms touchés et les deux commandes possibles. Le test fait ainsi échouer toute modification de code méthodologique non tranchée avant fusion.

## Monter la version d'un paquet de méthodologie

Quand les sources viennent d'un paquet externe, mettre à jour sa version modifie le code résolu : le test de CI devient rouge sur les noms concernés, ce qui est voulu. La marche à suivre :

1. mettre à jour la dépendance (fichier de verrouillage des dépendances inclus) ;
2. lancer `kedro example methodology check` ; la sortie liste les noms dont le code a changé ;
3. lire le journal des modifications du paquet et décider pour chaque nom : `--bump` si les valeurs produites changent, `--accept` sinon (par exemple un simple renommage interne ou une réécriture à résultat identique) ;
4. committer ensemble la montée de version et le verrou.

Même un changement qui ne touche pas au calcul peut modifier l'AST (un renommage de paquet, des chaînes littérales) : `--accept` est alors la bonne décision.

## Verrou ou invalidation ?

- Correction qui altère **toutes** les unités d'un nom : verrou (`--bump`), tout est recalculé à la passe planifiée suivante, et un run en échec est repris au suivant.
- Correction qui n'altère qu'un **périmètre** : [invalidation](freshness.md) restreinte par des filtres de périmètre (`kedro example invalidate-freshness ...`).
- Recalcul exceptionnel sans changement de code : [forçage ponctuel](freshness.md).

## Voir aussi

- [Registres de fraîcheur](freshness.md) : empreintes, forçage et invalidation.
- [Suivi d'exécution](tracking.md) : trackers, hooks et rapport publié par nœud.
- [Architecture](architecture.md)
- [Référence `methodology`](../reference/methodology.md) et [référence `cli`](../reference/cli.md)
