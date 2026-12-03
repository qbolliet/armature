"""Generic production skeleton of Kedro pipelines.

The package gathers what any pipeline brought to production needs, whatever
its domain: run tracking (protocol, trackers, MLflow adapter, run reports) and
the methodological lock (code digests deciding when results are recomputed).
It never imports a methodology package nor a project: the project hands it
its own declarations (report sections, lock sources) as arguments.
"""
