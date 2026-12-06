{{- /*
WorkflowTemplate du pipeline : un template DAG par point d'entrée, un template conteneur
générique (un nœud Kedro par pod), une enveloppe sérialisée par mutex et le gestionnaire
de fin (onExit). Le DAG vient du fichier files/dag-<kedroEnv>.yaml du chart du projet ;
les accolades doubles échappées sont des expressions Argo, recopiées telles quelles.
Paramètre : dict "root" (contexte du chart du projet) "values" (ses valeurs) "dag" (texte
du fichier DAG).
*/ -}}
{{- define "armature-pipeline.workflowtemplate" -}}
{{- $root := .root -}}
{{- $prepared := include "armature-pipeline.prepared" (dict "values" .values "dag" .dag) | fromYaml -}}
{{- $values := $prepared.values -}}
{{- $dag := $prepared.dag -}}
{{- $context := dict "root" $root "values" $values -}}
{{- $tag := include "armature-pipeline.imageTag" $context -}}
{{- $kedroTemplate := "kedro" -}}
{{- $exitTemplate := "exit-handler" -}}
{{- $taskInputs := list "kedro-node" "experiment" "cpu" "mem" "retries" -}}
{{- /* Borne du template : la plus longue des durées maximales des points d'entrée */ -}}
{{- $deadline := 0 -}}
{{- range $entry := $dag.entryPoints -}}
{{- $settings := merge (deepCopy (index $values.schedules.entryPoints $entry.name | default dict)) $values.schedules.defaults -}}
{{- $deadline = max $deadline (int $settings.activeDeadlineSeconds) -}}
{{- end -}}
apiVersion: argoproj.io/v1alpha1
kind: WorkflowTemplate
metadata:
  name: {{ $values.workflow.name }}
  namespace: {{ $root.Release.Namespace }}
  labels:
    {{- include "armature-pipeline.labels" $context | nindent 4 }}
  annotations:
    {{ $values.labelPrefix }}/kedro-env: {{ $values.kedroEnv | quote }}
spec:
  # Point d'entrée par défaut ; chaque CronWorkflow impose le sien
  entrypoint: {{ (first $dag.entryPoints).name }}
  serviceAccountName: {{ $values.serviceAccount.name }}
  {{- if $dag.exit }}
  # Gestionnaire de fin, quelle que soit l'issue de l'exécution
  onExit: {{ $exitTemplate }}
  {{- end }}
  {{- with $values.workflow.runMutex }}
  # Une seule exécution à la fois, tous points d'entrée confondus : une cadence lit les
  # sorties de l'autre et écrit dans les mêmes catalogues, elle attend donc sa fin
  synchronization: {mutex: {name: {{ . }}}}
  {{- end }}
  # Borne la plus large des points d'entrée ; chaque CronWorkflow impose la sienne
  activeDeadlineSeconds: {{ $deadline }}
  ttlStrategy: {secondsAfterSuccess: {{ $values.workflow.ttlSecondsAfterSuccess }}, secondsAfterFailure: {{ $values.workflow.ttlSecondsAfterFailure }}}
  podGC: {strategy: {{ $values.workflow.podGC }}}
  parallelism: {{ $values.workflow.parallelism }}
  arguments:
    parameters:
      # Étiquette de l'image (sha-<SHA court> immuable de préférence)
      - name: image-tag
        value: {{ $tag | quote }}
      {{- range $values.workflow.parameters }}
      - name: {{ .name }}
        value: {{ .value | default "" | toString | quote }}
      {{- end }}
  templates:
    {{- range $entry := $dag.entryPoints }}
    # Point d'entrée {{ $entry.name }} : nœuds tagués {{ $entry.tag }} ({{ len $entry.tasks }} tâches)
    - name: {{ $entry.name }}
      dag:
        tasks:
          {{- range $task := $entry.tasks }}
          - name: {{ $task.name }}
            {{- with $task.depends }}
            depends: {{ . | quote }}
            {{- end }}
            template: {{ if $task.mutex }}locked-{{ $task.mutex }}{{ else }}{{ $kedroTemplate }}{{ end }}
            arguments: {parameters: [ {name: kedro-node, value: {{ $task.node | quote }}}, {name: experiment, value: {{ $task.experiment | quote }}}, {name: cpu, value: {{ $task.cpu | toString | quote }}}, {name: mem, value: {{ $task.mem | toString | quote }}}, {name: retries, value: {{ $task.retries | toString | quote }}} ]}
          {{- end }}
    {{- end }}
    {{- range $mutex := $dag.mutexes }}
    # Tâche sérialisée par le mutex {{ $mutex }}, y compris entre exécutions concurrentes
    - name: locked-{{ $mutex }}
      inputs:
        parameters: [{{ range $index, $input := $taskInputs }}{{ if $index }}, {{ end }}{name: {{ $input }}}{{ end }}]
      synchronization: {mutex: {name: {{ $mutex }}}}
      steps:
        - - name: run
            template: {{ $kedroTemplate }}
            arguments:
              parameters:
                {{- range $input := $taskInputs }}
                - {name: {{ $input }}, value: "{{ printf "{{inputs.parameters.%s}}" $input }}"}
                {{- end }}
    {{- end }}
    {{- with $dag.exit }}
    # Gestionnaire de fin : {{ .node }}{{ if .mutex }}, sérialisé par le mutex {{ .mutex }}{{ end }}
    - name: {{ $exitTemplate }}
      {{- if .mutex }}
      synchronization: {mutex: {name: {{ .mutex }}}}
      {{- end }}
      steps:
        - - name: {{ .name }}
            template: {{ $kedroTemplate }}
            arguments: {parameters: [ {name: kedro-node, value: {{ .node | quote }}}, {name: experiment, value: {{ .experiment | quote }}}, {name: cpu, value: {{ .cpu | toString | quote }}}, {name: mem, value: {{ .mem | toString | quote }}}, {name: retries, value: {{ .retries | toString | quote }}} ]}
    {{- end }}
    # Template conteneur générique : un nœud Kedro du pipeline {{ $dag.podPipeline }} par pod
    - name: {{ $kedroTemplate }}
      inputs:
        parameters:
          {{- range $input := $taskInputs }}
          - name: {{ $input }}
          {{- end }}
      # Reprises sur erreur d'infrastructure uniquement (pod évincé, nœud perdu)
      retryStrategy: {limit: "{{ "{{inputs.parameters.retries}}" }}", retryPolicy: OnError}
      # Requêtes = limites : un dépassement mémoire est prévisible et isolé à la tâche
      podSpecPatch: |
        containers:
          - name: main
            resources:
              requests: {cpu: "{{ "{{inputs.parameters.cpu}}" }}", memory: "{{ "{{inputs.parameters.mem}}" }}Gi"}
              limits:   {cpu: "{{ "{{inputs.parameters.cpu}}" }}", memory: "{{ "{{inputs.parameters.mem}}" }}Gi"}
      container:
        image: "{{ $values.image.repository }}:{{ "{{workflow.parameters.image-tag}}" }}"
        imagePullPolicy: {{ include "armature-pipeline.pullPolicy" $context }}
        command: {{ toJson $values.workflow.command }}
        args:
          - --pipeline={{ $dag.podPipeline }}
          - --env={{ $values.kedroEnv }}
          - --nodes={{ "{{inputs.parameters.kedro-node}}" }}
          {{- with $values.workflow.kedroParams }}
          - --params={{ . }}
          {{- end }}
        env:
          # Environnement Kedro : les tâches du DAG suivent les cibles de cet environnement
          - {name: KEDRO_ENV, value: {{ $values.kedroEnv | quote }}}
          - {name: IMAGE_TAG, value: "{{ "{{workflow.parameters.image-tag}}" }}"}
          - {name: MLFLOW_EXPERIMENT_NAME, value: "{{ "{{inputs.parameters.experiment}}" }}"}
          - {name: WORKFLOW_ID, valueFrom: {fieldRef: {fieldPath: "metadata.labels['workflows.argoproj.io/workflow']"}}}
          # Parallélisme intra-pod : CPU du pod (os.cpu_count() verrait ceux du nœud)
          - {name: NUM_CPU, value: "{{ "{{inputs.parameters.cpu}}" }}"}
          # Métriques système des runs MLflow (onglet « System metrics »)
          - {name: MLFLOW_ENABLE_SYSTEM_METRICS_LOGGING, value: {{ ternary "true" "false" $dag.systemMetrics.enabled | quote }}}
          - {name: MLFLOW_SYSTEM_METRICS_SAMPLING_INTERVAL, value: {{ $dag.systemMetrics.samplingSeconds | toString | quote }}}
          {{- include "armature-pipeline.plainEnv" $context | indent 10 }}
          {{- include "armature-pipeline.secretEnv" (dict "context" $context "optional" false) | indent 10 }}
        {{- with include "armature-pipeline.secretEnvFrom" (dict "context" $context "optional" false) }}
        envFrom:
          {{- . | indent 10 }}
        {{- end }}
{{- end -}}
