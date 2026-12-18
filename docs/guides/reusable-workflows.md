# CI réutilisable

`armature` publie quatre workflows GitHub réutilisables (`workflow_call`). Un projet les appelle
depuis son dépôt, épinglés sur un tag d'`armature`, et n'écrit que ses déclencheurs et ses
entrées. Le dépôt `armature` les utilise lui-même pour sa propre CI.

| Workflow | Rôle | Permissions de l'appelant |
|---|---|---|
| `reusable-tests.yml` | `uv sync --frozen`, contrats d'import, pytest, `render-argo --check`, `config-check`, `armature chart sync --check` | `contents: read` |
| `reusable-helm.yml` | dépendances, lint, rendu sans cluster des préréglages, kubeconform (CRD Argo comprises), artefact des manifestes, publication OCI facultative | `contents: read` ; `packages: write` pour publier |
| `reusable-image.yml` | build Buildx avec cache, publication sur ghcr.io, argument de build `GIT_SHA` | `contents: read`, `packages: write` |
| `reusable-docs.yml` | `armature docs build` (mode strict), publication GitHub Pages facultative | `contents: read`, `pages: write`, `id-token: write` |

## Permissions et secrets

Les workflows réutilisables ne déclarent **aucune** permission. Un workflow appelé ne peut que
restreindre les droits que l'appelant lui accorde ; s'il en demandait davantage, GitHub
refuserait de lancer l'exécution. C'est donc l'appelant qui déclare les permissions nécessaires,
au niveau du workflow ou du job. `secrets: inherit` transmet ses secrets : `GITHUB_TOKEN` suffit
pour ghcr.io et Pages, et aucun autre secret n'est requis.

## Appel type

```yaml
# .github/workflows/ci.yml du projet
name: ci
on:
  pull_request:
  push:
    branches: [main]
    tags: ["v*"]

permissions:
  contents: read

jobs:
  tests:
    uses: qbolliet/armature/.github/workflows/reusable-tests.yml@v0.3.0
    with:
      uv-args: --group dev --extra mlflow --extra ducklake
      kedro-namespace: example
      config-check: true
      chart-sync: helm/example-pipeline
    secrets: inherit

  image:
    needs: tests
    if: github.event_name != 'pull_request'
    permissions:
      contents: read
      packages: write
    uses: qbolliet/armature/.github/workflows/reusable-image.yml@v0.3.0
    with:
      image-name: ghcr.io/example-org/example
    secrets: inherit

  charts:
    needs: tests
    permissions:
      contents: read
      packages: write
    uses: qbolliet/armature/.github/workflows/reusable-helm.yml@v0.3.0
    with:
      charts: helm/example-pipeline
      presets: '[{"name": "cloud", "chart": "helm/example-pipeline", "set": ["kedroEnv=cloud"]}]'
      publish: ${{ startsWith(github.ref, 'refs/tags/v') }}
      tag-prefix: v
      oci-repository: oci://ghcr.io/example-org/charts
    secrets: inherit
```

```yaml
# .github/workflows/docs.yml du projet
name: docs
on:
  push:
    branches: [main]

permissions:
  contents: read
  pages: write
  id-token: write

concurrency:
  group: pages
  cancel-in-progress: false

jobs:
  docs:
    uses: qbolliet/armature/.github/workflows/reusable-docs.yml@v0.3.0
    with:
      uv-args: --extra docs
    secrets: inherit
```

## Entrées

### `reusable-tests.yml`

| Entrée | Défaut | Rôle |
|---|---|---|
| `python-version` | `""` | version de Python ; vide : `.python-version` ou `requires-python` du projet |
| `uv-args` | `--group dev` | arguments de `uv sync --frozen` (groupes, extras) |
| `lint-imports` | `true` | contrats d'import (`.importlinter`) |
| `pytest-args` | `""` | arguments de pytest |
| `kedro-namespace` | `""` | groupe `kedro <namespace>` : lance `render-argo --check` ; vide : sans contrôle |
| `config-check` | `false` | lance `kedro <namespace> config-check` |
| `chart-sync` | `""` | charts backend dont les copies du socle sont contrôlées, séparés par des espaces |
| `platform-fragment` | `""` | dossier de la déclaration à une plateforme (`deploy/platform`) : lance `armature platform check` ; vide : sans contrôle |
| `api-fragment` | `false` | lance `kedro <namespace> api-fragment --check` (bloc `api` de `project.yaml` à jour) |

### `reusable-helm.yml`

| Entrée | Défaut | Rôle |
|---|---|---|
| `charts` | requis | charts applicatifs (dépendances, lint, empaquetage), séparés par des espaces |
| `lint-charts` | `""` | charts contrôlés par lint seulement (bibliothèques) |
| `presets` | requis | préréglages rendus, en JSON : `[{"name", "chart", "values": [...], "set": [...]}]` |
| `release`, `namespace` | `release`, `default` | nom de release et namespace du rendu |
| `publish`, `oci-repository` | `false`, `""` | publication OCI des charts applicatifs |
| `tag-prefix` | `""` | préfixe de l'étiquette git avant la version des charts (`v` pour `v1.2.3`), voir [ci-dessous](#version-des-charts-publies) |
| `helm-version`, `kubeconform-version` | `v4.3.1`, `v0.7.0` | versions des outils |
| `crd-schema-location` | catalogue datreeio, branche `main` | gabarit kubeconform des schémas de CRD ; à épingler sur un commit |
| `artifact-name` | `rendered-manifests` | nom de l'artefact des manifestes rendus, unique par appel |

#### Version des charts publiés

Quand `publish` est vrai sur une étiquette, chaque chart de `charts` doit porter dans `Chart.yaml`
la version de l'étiquette, privée de `tag-prefix`. Sinon le workflow échoue avant tout
empaquetage, en listant chart, version lue et version attendue. Sans cette garde, l'étiquette
`v1.3.0` d'un projet dont le chart est resté en `1.2.0` réécrirait le chart `1.2.0` du registre,
que des déploiements utilisent déjà.

!!! warning "Une étiquette n'est jamais réutilisée"
    Republier, c'est toujours publier une **nouvelle version** : corriger `Chart.yaml`, puis poser
    une étiquette nouvelle. Déplacer ou recréer une étiquette déjà publiée changerait le contenu
    d'une version que des clusters ont déjà téléchargée, sans que rien ne le signale.

Une publication sans étiquette (`workflow_dispatch` sur une branche) n'a pas de version attendue :
le contrôle est sauté, et le journal le dit. Un dépôt qui publie plusieurs charts à des versions
différentes les répartit entre plusieurs appels, chacun avec ses étiquettes et son `tag-prefix`
(`tag-prefix: backend-v` pour `backend-v1.2.3`).

### `reusable-image.yml`

| Entrée | Défaut | Rôle |
|---|---|---|
| `image-name` | requis | image publiée (`ghcr.io/<propriétaire>/<projet>`) |
| `dockerfile`, `context` | `docker/Dockerfile`, `.` | Dockerfile et contexte |
| `platforms` | `linux/amd64` | plateformes cibles |
| `tags` | SHA court, branche, `latest`, semver | règles de `docker/metadata-action` |
| `build-args` | `""` | arguments de build supplémentaires, un `NOM=valeur` par ligne |
| `push` | `true` | publication (sinon construction seule) |

### `reusable-docs.yml`

| Entrée | Défaut | Rôle |
|---|---|---|
| `uv-args` | `--extra docs` | arguments de `uv sync --frozen` |
| `config-file` | `mkdocs.yml` | configuration mkdocs |
| `deploy` | `true` | publication sur GitHub Pages (source « GitHub Actions », environnement `github-pages`) |

## Épinglage et mise à jour

Épinglez toujours un tag (`@v0.3.0`), jamais `@main` : les entrées d'un workflow réutilisable
évoluent avec le paquet. Une montée de version d'`armature` change ensemble le tag des
workflows, la source git du paquet et la version de la dépendance du chart backend.

## Voir aussi

- [Intégrer armature dans un projet Kedro](kedro-integration.md)
- [Déployer par ArgoCD](deploy-argocd.md)
