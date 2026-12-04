"""Rendering of the Argo DAG data of the Helm chart of a project.

``kedro <namespace> render-argo`` turns the pipelines of each Kedro
environment into a data file (one DAG per entry point declared in
``argo.yml``, exit handler, mutexes), written to ``helm/<chart>/files/`` and
checked against the code in CI. The chart templates turn it into a
``WorkflowTemplate`` and its ``CronWorkflow`` resources.
"""
