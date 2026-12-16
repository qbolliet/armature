"""Integration of a project with Kedro, kedro-mlflow and argo-kedro.

A Kedro project built on :mod:`armature` hands its identity and its
declarations to the modules below and keeps only its own configuration:

- :mod:`armature.kedro.settings` — :func:`~armature.kedro.settings.project_settings`,
  every value of the ``settings.py`` of the project (configuration loader and
  resolvers, hooks in their required order, disabled plugin hook);
- :mod:`armature.kedro.config` — configuration loaded as a Kedro session
  would, outside a session (:func:`~armature.kedro.config.load_parameters`);
- :mod:`armature.kedro.hooks` and :mod:`armature.kedro.mlflow_hook` — run
  hooks (tags, context, parallelism, failures) and the guarded MLflow hook;
- :mod:`armature.kedro.registry_dataset` and :mod:`armature.kedro.mlflow_datasets` —
  datasets of the freshness registries and of the tracking outputs of the nodes;
- :mod:`armature.kedro.datasets` and :mod:`armature.kedro.client_dataset` —
  datasets of the DuckLake tables and serving catalog (extra ``ducklake``) and of
  the API clients (extra ``downloads``);
- :mod:`armature.kedro.nodes` — shared plumbing of the nodes (reporting
  outputs, failure order, run settings);
- :mod:`armature.kedro.pipelines.maintenance` — factory of the
  end-of-workflow maintenance pipeline (extra ``ducklake``);
- :mod:`armature.kedro.cli` — :func:`~armature.kedro.cli.make_cli`, the
  commands of the project (``kedro <namespace> …``), with
  :mod:`armature.kedro.config_check`, :mod:`armature.kedro.docs_config` and
  :mod:`armature.kedro.invalidation` behind them.

The package imports nothing here, so that reading the configuration never
loads MLflow.
"""
