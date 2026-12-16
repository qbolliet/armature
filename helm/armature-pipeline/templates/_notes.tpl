{{- /*
Notes d'installation du backend : WorkflowTemplate, planifications, pré-vol et exécution
ponctuelle d'un point d'entrée.
Paramètre : dict "root" (contexte du chart du projet) "values" (ses valeurs) "dag" (texte
du fichier DAG).
*/ -}}
{{- define "armature-pipeline.notes" -}}
{{- $root := .root -}}
{{- $prepared := include "armature-pipeline.prepared" (dict "values" .values "dag" .dag) | fromYaml -}}
{{- $values := $prepared.values -}}
{{- $dag := $prepared.dag -}}
{{- $context := dict "root" $root "values" $values -}}
Pipeline {{ $values.workflow.name }} déployé (environnement Kedro {{ $values.kedroEnv }}, image {{ $values.image.repository }}:{{ include "armature-pipeline.imageTag" $context }}).

Découverte des services du namespace : {{ ternary "active" "désactivée" $values.discovery.enabled }} ; contrôleur Argo {{ include "armature-pipeline.argoVersion" $context }} (champ `{{ include "armature-pipeline.scheduleField" $context }}`).
Planifications ({{ $values.schedules.timezone }}){{ if $values.schedules.suspend }}, toutes SUSPENDUES{{ end }} :
{{- range $entry := $dag.entryPoints }}
  - {{ $values.workflow.name }}-{{ $entry.name }} : {{ (index $values.schedules.entryPoints $entry.name | default dict).cron | default $entry.cron }} ({{ len $entry.tasks }} tâches)
{{- end }}

Contrôle de pré-vol (secrets, MLflow, {{ if $values.ducklake.enabled }}PostgreSQL, {{ end }}S3, sans afficher de valeur), hook
PreSync sous ArgoCD, sinon :
  helm test {{ $root.Release.Name }} -n {{ $root.Release.Namespace }} --logs

Exécution ponctuelle d'un point d'entrée :
  kubectl create -f - <<'YAML'
  apiVersion: argoproj.io/v1alpha1
  kind: Workflow
  metadata: {generateName: {{ $values.workflow.name }}-{{ (first $dag.entryPoints).name }}-manual-}
  spec:
    workflowTemplateRef: {name: {{ $values.workflow.name }}}
    entrypoint: {{ (first $dag.entryPoints).name }}
  YAML
{{- end -}}
