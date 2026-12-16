{{/*
Fonctions communes de la bibliothèque armature-pipeline : valeurs par défaut neutres et
valeurs requises, noms, labels, lecture du DAG, découverte facultative des services du
namespace et environnement des pods.

Toutes les fonctions publiques reçoivent un dictionnaire `(dict "root" $ "values" .Values
"dag" <texte du fichier files/dag-<kedroEnv>.yaml>)` : `root` est le contexte du chart du
projet (son nom, sa version, sa release, ses fichiers), `values` ses valeurs. Les
fonctions internes reçoivent le contexte préparé `(dict "root" … "values" … "dag" …)`,
valeurs complétées par les défauts et DAG relu.
*/}}

{{/*
Valeurs par défaut neutres : aucun nom de projet, aucun service ni secret présumé. Les
noms (template, commande, image, compte de service, préfixe des labels, environnement
Kedro) n'ont pas de défaut : ils sont requis (voir armature-pipeline.values).
*/}}
{{- define "armature-pipeline.defaults" -}}
nameOverride: ""
labelPrefix: ""
kedroEnv: ""
discovery:
  enabled: false
image:
  repository: ""
  tag: ""
  pullPolicy: ""
workflow:
  name: ""
  labels: {}
  parallelism: 4
  ttlSecondsAfterSuccess: 259200
  ttlSecondsAfterFailure: 604800
  podGC: OnPodSuccess
  runMutex: ""
  command: []
  parameters: []
  kedroParams: ""
schedules:
  suspend: false
  timezone: UTC
  concurrencyPolicy: Forbid
  defaults:
    activeDeadlineSeconds: 86400
    startingDeadlineSeconds: 3600
    historyLimit: 5
  entryPoints: {}
argo:
  version: ""
  controllerNamespace: ""
serviceAccount:
  create: false
  name: ""
env: {}
secretEnv: {}
extraSecretEnvFrom: []
ducklake:
  enabled: true
postgres:
  existingSecret: ""
  port: "5432"
mlflow:
  existingSecret: ""
  url: ""
secrets:
  create: false
  data: {}
preflight:
  enabled: true
  s3Path: ""
  timeoutSeconds: 15
  resources:
    cpu: "1"
    memory: 1Gi
{{- end -}}

{{/*
Fusion récursive de deux dictionnaires, rendue en YAML : les clés de `override`
l'emportent, y compris les valeurs vides (`false`, "", 0), que la fonction `merge` de
sprig remplacerait par celles de `base` ; les listes sont remplacées en entier.
Paramètre : dict "base" "override".
*/}}
{{- define "armature-pipeline.merge" -}}
{{- $out := deepCopy .base -}}
{{- range $key, $value := .override -}}
{{- $current := index $out $key -}}
{{- if and (kindIs "map" $value) (kindIs "map" $current) -}}
{{- $_ := set $out $key (include "armature-pipeline.merge" (dict "base" $current "override" $value) | fromYaml) -}}
{{- else -}}
{{- $_ := set $out $key $value -}}
{{- end -}}
{{- end -}}
{{- toYaml $out -}}
{{- end -}}

{{/*
Valeurs effectives (YAML) : défauts neutres complétés par les valeurs du projet, puis
contrôle des noms requis, sans lesquels les ressources n'auraient pas de nom stable.
Paramètre : valeurs du chart du projet.
*/}}
{{- define "armature-pipeline.values" -}}
{{- $values := include "armature-pipeline.merge" (dict "base" (include "armature-pipeline.defaults" . | fromYaml) "override" .) | fromYaml -}}
{{- $_ := required "workflow.name : nom du WorkflowTemplate requis (les CronWorkflow s'appellent <name>-<point d'entrée>)" $values.workflow.name -}}
{{- if not $values.workflow.command -}}
{{- fail "workflow.command : commande des pods requise (ex. [python, -m, <paquet du projet>])" -}}
{{- end -}}
{{- $_ = required "image.repository : dépôt de l'image du pipeline requis" $values.image.repository -}}
{{- $_ = required "serviceAccount.name : compte de service des pods requis (existant, ou créé si serviceAccount.create)" $values.serviceAccount.name -}}
{{- $_ = required "kedroEnv : environnement Kedro des pods requis (choisit aussi files/dag-<kedroEnv>.yaml)" $values.kedroEnv -}}
{{- $_ = required "labelPrefix : préfixe des labels et annotations du projet requis (ex. mon-projet → mon-projet/kedro-env)" $values.labelPrefix -}}
{{- /* Type contrôlé ici : la chaîne "false" serait vraie, et maintiendrait sans bruit l'exigence de PostgreSQL */ -}}
{{- if not (and (kindIs "map" $values.ducklake) (kindIs "bool" $values.ducklake.enabled)) -}}
{{- fail "ducklake.enabled : booléen attendu (false pour un projet sans DuckLake)" -}}
{{- end -}}
{{- toYaml $values -}}
{{- end -}}

{{/* Nom de base des ressources (label app.kubernetes.io/name). Paramètre : contexte préparé */}}
{{- define "armature-pipeline.name" -}}
{{- default .root.Chart.Name .values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{/* Labels standard de toutes les ressources. Paramètre : contexte préparé */}}
{{- define "armature-pipeline.labels" -}}
app.kubernetes.io/name: {{ include "armature-pipeline.name" . }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/version: {{ include "armature-pipeline.imageTag" . | quote }}
app.kubernetes.io/managed-by: {{ .root.Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .root.Chart.Name .root.Chart.Version | replace "+" "_" }}
{{- range $key, $value := .values.workflow.labels }}
{{ $key }}: {{ $value | quote }}
{{- end }}
{{- end -}}

{{/* Étiquette d'image : valeur explicite, sinon appVersion du chart du projet. Paramètre : contexte préparé */}}
{{- define "armature-pipeline.imageTag" -}}
{{- .values.image.tag | default .root.Chart.AppVersion -}}
{{- end -}}

{{/*
Politique de téléchargement : valeur explicite, sinon IfNotPresent pour une étiquette
immuable (sha-<SHA> ou version X.Y.Z), Always pour une étiquette mobile (branche, latest),
dont le contenu change sans que le nom change.
Paramètre : contexte préparé.
*/}}
{{- define "armature-pipeline.pullPolicy" -}}
{{- if .values.image.pullPolicy -}}
{{- .values.image.pullPolicy -}}
{{- else if regexMatch "^(sha-[0-9a-f]{7,40}|v?[0-9]+\\.[0-9]+\\.[0-9]+.*)$" (include "armature-pipeline.imageTag" .) -}}
IfNotPresent
{{- else -}}
Always
{{- end -}}
{{- end -}}

{{/*
Données du DAG de l'environnement Kedro, rendues en YAML ; l'appelant les relit par
fromYaml. Le chart du projet lit le fichier files/dag-<kedroEnv>.yaml (ses propres
fichiers) et en passe le texte ; échec explicite pour un environnement non rendu ou un
format de fichier inattendu.
Paramètre : dict "values" (valeurs effectives) "dag" (texte du fichier).
*/}}
{{- define "armature-pipeline.dag" -}}
{{- $path := printf "files/dag-%s.yaml" .values.kedroEnv -}}
{{- $text := .dag | default "" -}}
{{- if not $text -}}
{{- fail (printf "kedroEnv: aucun fichier %s dans le chart du projet (environnements rendus par la commande render-argo du projet, liste chart_environments de argo.yml)" $path) -}}
{{- end -}}
{{- $dag := fromYaml $text -}}
{{- if hasKey $dag "Error" -}}
{{- fail (printf "%s : YAML illisible (%s)" $path $dag.Error) -}}
{{- end -}}
{{- if ne (int $dag.formatVersion) 1 -}}
{{- fail (printf "%s : format %v non pris en charge par ce chart (attendu : 1)" $path $dag.formatVersion) -}}
{{- end -}}
{{- toYaml $dag -}}
{{- end -}}

{{/*
Contexte préparé (YAML) des fonctions internes : valeurs effectives et DAG relu.
Paramètre : dict "values" (valeurs du chart du projet) "dag" (texte du fichier DAG,
facultatif pour les ressources qui n'en dépendent pas).
*/}}
{{- define "armature-pipeline.prepared" -}}
{{- $values := include "armature-pipeline.values" .values | fromYaml -}}
values:
  {{- toYaml $values | nindent 2 }}
{{- if hasKey . "dag" }}
dag:
  {{- include "armature-pipeline.dag" (dict "values" $values "dag" .dag) | nindent 2 }}
{{- end }}
{{- end -}}

{{/*
Version du contrôleur Argo : valeur explicite `argo.version`. Sans valeur, et seulement si
la découverte est activée (`discovery.enabled`, installation par `helm install/upgrade`
avec accès au cluster), étiquette de l'image d'un Deployment du namespace du contrôleur
dont une image contient `workflow-controller`. Un rendu sans cluster (ArgoCD, `helm
template`) n'interroge jamais le cluster : la version y est requise.
Paramètre : contexte préparé.
*/}}
{{- define "armature-pipeline.argoVersion" -}}
{{- $version := .values.argo.version | default "" | toString -}}
{{- if and (not $version) .values.discovery.enabled -}}
{{- $namespace := .values.argo.controllerNamespace | default .root.Release.Namespace -}}
{{- $deployments := lookup "apps/v1" "Deployment" $namespace "" | default dict -}}
{{- range $deployment := ($deployments.items | default list) -}}
{{- range $container := $deployment.spec.template.spec.containers -}}
{{- if and (not $version) (contains "workflow-controller:" $container.image) -}}
{{- $version = last (splitList ":" $container.image) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- if not $version -}}
{{- fail "argo.version : version du contrôleur Argo Workflows requise (ex. \"3.6\"), faute de quoi le champ de planification des CronWorkflow ne peut être choisi ; la découverte (discovery.enabled) ne la trouve qu'avec accès au cluster" -}}
{{- end -}}
{{- $version | trimPrefix "v" -}}
{{- end -}}

{{/* Champ de planification d'un CronWorkflow : liste à partir d'Argo 3.6. Paramètre : contexte préparé */}}
{{- define "armature-pipeline.scheduleField" -}}
{{- $version := include "armature-pipeline.argoVersion" . -}}
{{- $parts := splitList "." $version -}}
{{- $normalised := printf "%s.%s.0" (index $parts 0) (index $parts 1 | default "0") -}}
{{- if semverCompare ">=3.6.0-0" $normalised -}}schedules{{- else -}}schedule{{- end -}}
{{- end -}}

{{/*
Nom du premier secret du namespace annoté `onyxia/discovery: <type>` (convention de
découverte des services du catalogue Onyxia) ; vide si la découverte est désactivée, ou
sans accès au cluster.
Paramètre : dict "context" (contexte préparé) "type" (type de service : postgres, mlflow).
*/}}
{{- define "armature-pipeline.discoveredSecret" -}}
{{- $context := .context -}}
{{- $found := "" -}}
{{- if $context.values.discovery.enabled -}}
{{- $secrets := lookup "v1" "Secret" $context.root.Release.Namespace "" | default dict -}}
{{- range $secret := ($secrets.items | default list) -}}
{{- $annotations := $secret.metadata.annotations | default dict -}}
{{- if and (not $found) (eq (index $annotations "onyxia/discovery" | default "" | toString) $.type) -}}
{{- $found = $secret.metadata.name -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- $found -}}
{{- end -}}

{{/*
Variables d'environnement issues de secrets (liste `env` d'un conteneur) : variables
`secretEnv`, PostgreSQL et MLflow découverts quand aucun secret existant n'est nommé, URL
MLflow explicite. PostgreSQL porte les catalogues DuckLake : il n'est ni exigé ni découvert
avec `ducklake.enabled: false`. Les références d'un pod de test sont facultatives (`optional`), pour
qu'une clé absente soit signalée par le contrôle au lieu de bloquer le démarrage.
Paramètre : dict "context" (contexte préparé) "optional" (booléen).
*/}}
{{- define "armature-pipeline.secretEnv" -}}
{{- $values := .context.values -}}
{{- $optional := .optional -}}
{{- range $name, $ref := $values.secretEnv }}
- {name: {{ $name }}, valueFrom: {secretKeyRef: {name: {{ $ref.secret }}, key: {{ $ref.key }}{{ if $optional }}, optional: true{{ end }}}}}
{{- end }}
{{- if and $values.ducklake.enabled (not $values.postgres.existingSecret) }}
{{- $secret := include "armature-pipeline.discoveredSecret" (dict "context" .context "type" "postgres") }}
{{- if not $secret }}
{{- fail "postgres.existingSecret : aucun secret nommé et aucun secret PostgreSQL découvert (onyxia/discovery: postgres, découverte active avec accès au cluster seulement)" }}
{{- end }}
# PostgreSQL découvert ({{ $secret }}) : clés du service projetées sur les variables PG*
{{- range $variable, $key := dict "PGHOST" "postgres-service" "PGUSER" "postgres-username" "PGPASSWORD" "postgres-password" "PGDATABASE" "postgres-database" "PGADMINUSER" "postgres-username" }}
- {name: {{ $variable }}, valueFrom: {secretKeyRef: {name: {{ $secret }}, key: {{ $key }}{{ if $optional }}, optional: true{{ end }}}}}
{{- end }}
- {name: PGPORT, value: {{ $values.postgres.port | quote }}}
{{- end }}
{{- if not $values.mlflow.existingSecret }}
{{- $secret := include "armature-pipeline.discoveredSecret" (dict "context" .context "type" "mlflow") }}
{{- if $secret }}
# MLflow découvert ({{ $secret }})
{{- range $variable, $key := dict "MLFLOW_TRACKING_URI" "uri" "MLFLOW_TRACKING_USERNAME" "MLFLOW_TRACKING_USERNAME" "MLFLOW_TRACKING_PASSWORD" "MLFLOW_TRACKING_PASSWORD" }}
{{- if or (ne $variable "MLFLOW_TRACKING_URI") (not $values.mlflow.url) }}
- {name: {{ $variable }}, valueFrom: {secretKeyRef: {name: {{ $secret }}, key: {{ $key }}, optional: true}}}
{{- end }}
{{- end }}
{{- end }}
{{- end }}
{{- if $values.mlflow.url }}
# URL MLflow explicite, prioritaire sur celle du secret
- {name: MLFLOW_TRACKING_URI, value: {{ $values.mlflow.url | quote }}}
{{- end }}
{{- end -}}

{{/*
Secrets exposés en entier (liste `envFrom` d'un conteneur), vide si aucun.
Paramètre : dict "context" (contexte préparé) "optional" (booléen).
*/}}
{{- define "armature-pipeline.secretEnvFrom" -}}
{{- $values := .context.values -}}
{{- $optional := .optional -}}
{{- $names := list -}}
{{- with $values.postgres.existingSecret }}{{ $names = append $names . }}{{ end -}}
{{- with $values.mlflow.existingSecret }}{{ $names = append $names . }}{{ end -}}
{{- $names = concat $names ($values.extraSecretEnvFrom | default list) -}}
{{- range $name := $names }}
- secretRef: {name: {{ $name }}{{ if $optional }}, optional: true{{ end }}}
{{- end }}
{{- end -}}

{{/* Variables non secrètes des pods (valeurs `env`), triées par nom. Paramètre : contexte préparé */}}
{{- define "armature-pipeline.plainEnv" -}}
{{- range $name, $value := .values.env }}
- {name: {{ $name }}, value: {{ $value | toString | quote }}}
{{- end }}
{{- end -}}
