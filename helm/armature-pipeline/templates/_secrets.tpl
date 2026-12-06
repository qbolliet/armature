{{- /*
Secrets créés par le chart (désactivé par défaut), réservés aux installations hors
plateforme : valeurs fournies à l'installation, jamais par un fichier versionné ni tirées
au hasard (un rendu sans cluster les régénérerait à chaque synchronisation). Conservés à
la désinstallation, pour ne pas priver de leurs identifiants les autres consommateurs
(frontend, sessions interactives).
Paramètre : dict "root" (contexte du chart du projet) "values" (ses valeurs).
*/ -}}
{{- define "armature-pipeline.secrets" -}}
{{- $root := .root -}}
{{- $values := (include "armature-pipeline.prepared" (dict "values" .values) | fromYaml).values -}}
{{- $context := dict "root" $root "values" $values -}}
{{- if $values.secrets.create }}
{{- range $name, $data := $values.secrets.data }}
---
apiVersion: v1
kind: Secret
metadata:
  name: {{ $name }}
  namespace: {{ $root.Release.Namespace }}
  labels:
    {{- include "armature-pipeline.labels" $context | nindent 4 }}
  annotations:
    helm.sh/resource-policy: keep
type: Opaque
stringData:
  {{- range $key, $value := $data }}
  {{ $key }}: {{ $value | toString | quote }}
  {{- end }}
{{- end }}
{{- end }}
{{- end -}}
