"""Registry of the step-specific content of the run reports.

The report engine (:mod:`armature.tracking.report`) knows how to evaluate the
checks and render a report, but not what is worth showing for a given step of
a given project. Each project declares it once, as a registry mapping the name
of a step (``StepResult.step``) to two builders:

* ``key_figures(metrics) -> list[str]``: the key figures of the run
  description;
* ``sections(metrics, artifacts) -> list[Section]``: the sections of the HTML
  report.

The registry is handed explicitly to the code that builds a report: there is
no global registry, so that two projects (or two tests) never share state.
"""
# Importation des modules
# Modules de base
from __future__ import annotations
from types import MappingProxyType
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Tuple
# Modules du package
from .report import Section

# Constructeur des chiffres clés d'une étape : métriques -> lignes de texte
KeyFigures = Callable[[Mapping[str, float]], List[str]]
# Constructeur des sections d'une étape : (métriques, artefacts) -> sections du rapport
SectionsBuilder = Callable[[Mapping[str, float], Mapping[str, Any]], List[Section]]
# Mise en page d'une étape : couple (chiffres clés, sections), chacun facultatif
Layout = Tuple[Optional[KeyFigures], Optional[SectionsBuilder]]


# Registre immuable des mises en page par étape
class SectionsRegistry:
    """Immutable mapping ``step -> (key_figures, sections)`` read by the report engine.

    Args:
        layouts: Builders of each step, as ``{step: (key_figures, sections)}``.
            Either builder may be ``None``. ``None`` or empty: no step has a
            dedicated layout.

    Raises:
        TypeError: If a layout is not a pair, or holds a non-callable builder.

    Examples:
        >>> def figures(metrics):
        ...     return [f"{len(metrics)} métrique(s)"]
        >>> registry = SectionsRegistry({"estimation": (figures, None)})
        >>> key_figures, sections = registry.layout("estimation")
        >>> key_figures({"a": 1.0}), sections
        (['1 métrique(s)'], None)
        >>> registry.layout("unknown")
        (None, None)
        >>> "estimation" in registry, registry.steps
        (True, ('estimation',))
    """

    # Initialisation
    def __init__(self, layouts: Optional[Mapping[str, Layout]] = None) -> None:
        checked: Dict[str, Layout] = {}
        for step, layout in dict(layouts or {}).items():
            # Vérification de la forme : couple de constructeurs appelables ou absents
            if not isinstance(layout, tuple) or len(layout) != 2:
                raise TypeError(f"layout of step {step!r} must be a (key_figures, sections) pair")
            for builder in layout:
                if builder is not None and not callable(builder):
                    raise TypeError(f"layout of step {step!r} holds a non-callable builder: {builder!r}")
            checked[str(step)] = (layout[0], layout[1])
        # Vue en lecture seule : le registre ne change plus après sa construction
        self._layouts: Mapping[str, Layout] = MappingProxyType(checked)

    def layout(self, step: str) -> Layout:
        """Return the key-figure and section builders of a step.

        Args:
            step: Name of the step (``StepResult.step``).

        Returns:
            ``(key_figures, sections)``; ``(None, None)`` for a step without
            dedicated layout.
        """
        return self._layouts.get(step, (None, None))

    @property
    def steps(self) -> Tuple[str, ...]:
        """Steps having a dedicated layout, in declaration order."""
        return tuple(self._layouts)

    def __contains__(self, step: object) -> bool:
        """Tell whether a step has a dedicated layout."""
        return step in self._layouts

    def __iter__(self) -> Iterator[str]:
        """Iterate over the steps having a dedicated layout."""
        return iter(self._layouts)

    def __len__(self) -> int:
        """Number of steps having a dedicated layout."""
        return len(self._layouts)

    def __repr__(self) -> str:
        """Readable representation listing the steps."""
        return f"SectionsRegistry(steps={list(self._layouts)!r})"
