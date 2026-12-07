"""Deployment of a project: Argo DAG data and files of its backend Helm chart.

``kedro <namespace> render-argo`` turns the pipelines of each Kedro
environment into a data file (one DAG per entry point declared in
``argo.yml``, exit handler, mutexes), written to ``helm/<chart>/files/`` and
checked against the code in CI. The chart templates turn it into a
``WorkflowTemplate`` and its ``CronWorkflow`` resources.

:mod:`armature.deploy.chart` copies into that chart the files shipped by
armature (pre-flight script, values schema), read by the ``armature-pipeline``
library templates (``armature chart sync``).
"""
