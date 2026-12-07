"""Generic production skeleton of Kedro pipelines.

The package gathers what any pipeline brought to production needs, whatever
its domain:

- DuckLake access (:mod:`armature.ducklake`): schema locations, connectors,
  table write handles, cursors of the downstream steps and maintenance
  operations;
- freshness registries (:mod:`armature.freshness`): units of work,
  methodological fingerprints, one-off forcing and the decision of what to
  recompute;
- the serving catalog read by the dashboards (:mod:`armature.serving`);
- generic steps (:mod:`armature.steps`): step results, DuckLake maintenance,
  download of a ``statflows`` source from the query planner of a project,
  publication of the served tables from its SQL fragments;
- parallelism inside a pod (:mod:`armature.parallel`);
- run tracking (protocol, trackers, MLflow adapter, run reports and their
  publication) and the methodological lock (code digests deciding when
  results are recomputed);
- the Kedro integration (:mod:`armature.kedro`): project settings, run
  hooks, datasets, node plumbing, the maintenance pipeline and the
  ``kedro <namespace> …`` commands;
- the rendering of the Argo DAG data read by the Helm chart
  (:mod:`armature.deploy`).

It never imports a methodology package nor a project: the project hands it its
own declarations (identity, report sections, lock sources, scope filters of a
forcing, step of a unit run, catalog expectations, invalidable steps, query
planners, SQL fragments of the served tables) as arguments, and knows no
execution frequency: entry points pair free node tags with free cron schedules.
"""
