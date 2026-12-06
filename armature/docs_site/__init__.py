"""Documentation site of a project built on armature.

* :mod:`armature.docs_site.plugin` — mkdocs plugin injecting the generated pages
  (parameter reference, kedro-viz rendering) while the site is built, never
  writing them into ``docs/``;
* :mod:`armature.docs_site.build` — ``armature docs build``, the build of the
  whole site.

Needs the ``docs`` extra (mkdocs, kedro-viz, ruamel.yaml).
"""
