"""Backend of forecast-toy: Kedro pipelines built on armature.

* :mod:`forecast_toy.models` — the methodology (forecasting model),
  independent of Kedro, MLflow and armature;
* :mod:`forecast_toy.steps` — the computation steps (pure functions);
* :mod:`forecast_toy.pipelines` — the Kedro nodes and pipelines;
* :mod:`forecast_toy.settings`, :mod:`forecast_toy.cli` — the project
  settings and commands (`kedro forecast …`), built by armature.
"""
