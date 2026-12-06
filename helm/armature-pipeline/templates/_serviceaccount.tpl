{{- /*
Compte de service des pods des workflows et droits minimaux de l'exécuteur Argo (compte
rendu des tâches par `workflowtaskresults`). Quand le compte appartient déjà à
l'installation d'Argo Workflows (cas d'Onyxia), `serviceAccount.create` reste faux.
Paramètre : dict "root" (contexte du chart du projet) "values" (ses valeurs).
*/ -}}
{{- define "armature-pipeline.serviceaccount" -}}
{{- $root := .root -}}
{{- $values := (include "armature-pipeline.prepared" (dict "values" .values) | fromYaml).values -}}
{{- $context := dict "root" $root "values" $values -}}
{{- if $values.serviceAccount.create }}
apiVersion: v1
kind: ServiceAccount
metadata:
  name: {{ $values.serviceAccount.name }}
  namespace: {{ $root.Release.Namespace }}
  labels:
    {{- include "armature-pipeline.labels" $context | nindent 4 }}
---
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: {{ $values.serviceAccount.name }}-executor
  namespace: {{ $root.Release.Namespace }}
  labels:
    {{- include "armature-pipeline.labels" $context | nindent 4 }}
rules:
  - apiGroups: [argoproj.io]
    resources: [workflowtaskresults]
    verbs: [create, patch]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: {{ $values.serviceAccount.name }}-executor
  namespace: {{ $root.Release.Namespace }}
  labels:
    {{- include "armature-pipeline.labels" $context | nindent 4 }}
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: {{ $values.serviceAccount.name }}-executor
subjects:
  - kind: ServiceAccount
    name: {{ $values.serviceAccount.name }}
    namespace: {{ $root.Release.Namespace }}
{{- end }}
{{- end -}}
