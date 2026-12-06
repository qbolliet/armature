{{- /*
CronWorkflow d'un point d'entrée : instancie le WorkflowTemplate avec son point d'entrée
et sa durée maximale. Un document par point d'entrée du fichier DAG.
Paramètre : dict "root" (contexte du chart du projet) "values" (ses valeurs) "dag" (texte
du fichier DAG).
*/ -}}
{{- define "armature-pipeline.cronworkflows" -}}
{{- $root := .root -}}
{{- $prepared := include "armature-pipeline.prepared" (dict "values" .values "dag" .dag) | fromYaml -}}
{{- $values := $prepared.values -}}
{{- $dag := $prepared.dag -}}
{{- $context := dict "root" $root "values" $values -}}
{{- $field := include "armature-pipeline.scheduleField" $context -}}
{{- range $entry := $dag.entryPoints }}
{{- $settings := merge (deepCopy (index $values.schedules.entryPoints $entry.name | default dict)) $values.schedules.defaults }}
{{- $cron := $settings.cron | default $entry.cron }}
{{- $suspend := $values.schedules.suspend }}
{{- if hasKey $settings "suspend" }}{{ if not (kindIs "invalid" $settings.suspend) }}{{ $suspend = $settings.suspend }}{{ end }}{{ end }}
---
apiVersion: argoproj.io/v1alpha1
kind: CronWorkflow
metadata:
  name: {{ $values.workflow.name }}-{{ $entry.name }}
  namespace: {{ $root.Release.Namespace }}
  labels:
    {{- include "armature-pipeline.labels" $context | nindent 4 }}
  annotations:
    {{ $values.labelPrefix }}/kedro-env: {{ $values.kedroEnv | quote }}
spec:
  {{- if eq $field "schedules" }}
  schedules: [ {{ $cron | quote }} ]
  {{- else }}
  # Contrôleur Argo antérieur à 3.6 : une seule planification
  schedule: {{ $cron | quote }}
  {{- end }}
  timezone: {{ $values.schedules.timezone }}
  suspend: {{ $suspend }}
  # Une exécution à la fois par point d'entrée ; l'exclusion entre points d'entrée est le
  # mutex d'exécution du WorkflowTemplate
  concurrencyPolicy: {{ $values.schedules.concurrencyPolicy }}
  startingDeadlineSeconds: {{ $settings.startingDeadlineSeconds }}
  successfulJobsHistoryLimit: {{ $settings.historyLimit }}
  failedJobsHistoryLimit: {{ $settings.historyLimit }}
  workflowMetadata:
    labels:
      {{ $values.labelPrefix }}/entry-point: {{ $entry.name }}
  workflowSpec:
    workflowTemplateRef: {name: {{ $values.workflow.name }}}
    # Surcharge du point d'entrée et de la durée maximale du template
    entrypoint: {{ $entry.name }}
    activeDeadlineSeconds: {{ $settings.activeDeadlineSeconds }}
{{- end }}
{{- end -}}
