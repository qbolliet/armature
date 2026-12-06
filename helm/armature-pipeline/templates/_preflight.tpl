{{- /*
Contrôle de pré-vol : un pod de l'image du pipeline, avec le même environnement que les
tâches, vérifie la présence des clés de secrets et l'accès à MLflow, PostgreSQL et S3,
sans afficher aucune valeur. Références de secrets facultatives : une clé absente est
signalée par le contrôle au lieu de bloquer le démarrage du pod.

Double déclenchement : `helm test <release>` (annotation helm.sh/hook: test) pour une
installation par Helm, et hook PreSync pour ArgoCD, qui ignore les hooks Helm quand ses
propres annotations sont présentes et n'exécute jamais les hooks de test. Le ConfigMap du
script passe avant le pod (poids Helm -1, vague ArgoCD -1).

Le script est lu dans files/armature/preflight.py du chart du projet, copie du fichier
livré par le paquet Python armature (commande `armature chart sync`).
Paramètre : dict "root" (contexte du chart du projet) "values" (ses valeurs).
*/ -}}
{{- define "armature-pipeline.preflight" -}}
{{- $root := .root -}}
{{- $values := (include "armature-pipeline.prepared" (dict "values" .values) | fromYaml).values -}}
{{- $context := dict "root" $root "values" $values -}}
{{- if $values.preflight.enabled }}
{{- $script := $root.Files.Get "files/armature/preflight.py" }}
{{- if not $script }}
{{- fail "files/armature/preflight.py absent du chart du projet : lancer `armature chart sync <chart>`" }}
{{- end }}
{{- $required := concat (keys $values.secretEnv | sortAlpha) (list "PGHOST" "PGPORT" "PGUSER" "PGPASSWORD" "MLFLOW_TRACKING_URI") }}
apiVersion: v1
kind: ConfigMap
metadata:
  name: {{ $values.workflow.name }}-preflight
  namespace: {{ $root.Release.Namespace }}
  labels:
    {{- include "armature-pipeline.labels" $context | nindent 4 }}
  annotations:
    helm.sh/hook: test
    helm.sh/hook-weight: "-1"
    helm.sh/hook-delete-policy: before-hook-creation,hook-succeeded
    argocd.argoproj.io/hook: PreSync
    argocd.argoproj.io/hook-delete-policy: BeforeHookCreation,HookSucceeded
    argocd.argoproj.io/sync-wave: "-1"
data:
  preflight.py: |
    {{- $script | nindent 4 }}
---
apiVersion: v1
kind: Pod
metadata:
  name: {{ $values.workflow.name }}-preflight
  namespace: {{ $root.Release.Namespace }}
  labels:
    {{- include "armature-pipeline.labels" $context | nindent 4 }}
  annotations:
    helm.sh/hook: test
    helm.sh/hook-delete-policy: before-hook-creation,hook-succeeded
    argocd.argoproj.io/hook: PreSync
    argocd.argoproj.io/hook-delete-policy: BeforeHookCreation,HookSucceeded
spec:
  restartPolicy: Never
  serviceAccountName: {{ $values.serviceAccount.name }}
  containers:
    - name: preflight
      image: "{{ $values.image.repository }}:{{ include "armature-pipeline.imageTag" $context }}"
      imagePullPolicy: {{ include "armature-pipeline.pullPolicy" $context }}
      command: [python, /preflight/preflight.py]
      resources:
        requests: {cpu: {{ $values.preflight.resources.cpu | quote }}, memory: {{ $values.preflight.resources.memory | quote }}}
        limits: {cpu: {{ $values.preflight.resources.cpu | quote }}, memory: {{ $values.preflight.resources.memory | quote }}}
      env:
        - {name: PREFLIGHT_REQUIRED, value: {{ join " " $required | quote }}}
        - {name: PREFLIGHT_S3_PATH, value: {{ $values.preflight.s3Path | default "" | quote }}}
        - {name: PREFLIGHT_TIMEOUT, value: {{ $values.preflight.timeoutSeconds | toString | quote }}}
        {{- include "armature-pipeline.plainEnv" $context | indent 8 }}
        {{- include "armature-pipeline.secretEnv" (dict "context" $context "optional" true) | indent 8 }}
      {{- with include "armature-pipeline.secretEnvFrom" (dict "context" $context "optional" true) }}
      envFrom:
        {{- . | indent 8 }}
      {{- end }}
      volumeMounts:
        - {name: preflight, mountPath: /preflight, readOnly: true}
  volumes:
    - name: preflight
      configMap: {name: {{ $values.workflow.name }}-preflight}
{{- end }}
{{- end -}}
