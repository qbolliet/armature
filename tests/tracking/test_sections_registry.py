"""Registre des sections du rapport de run : mise en page par étape, injectée explicitement."""

from __future__ import annotations

import pytest

from armature.tracking.report import Section
from armature.tracking.sections import SectionsRegistry


def _figures(metrics):
    return [f"{len(metrics)} métrique(s)"]


def _sections(metrics, artifacts):
    return [Section("Résumé", notes=[f"{len(artifacts)} artefact(s)"])]


def test_layout_of_a_declared_and_of_an_unknown_step() -> None:
    registry = SectionsRegistry({"fit": (_figures, _sections), "serving": (None, _sections)})
    assert registry.layout("fit") == (_figures, _sections)
    assert registry.layout("serving") == (None, _sections)
    assert registry.layout("unknown") == (None, None)
    assert registry.steps == ("fit", "serving") and len(registry) == 2
    assert "fit" in registry and "unknown" not in registry and list(registry) == ["fit", "serving"]


def test_empty_registry_has_no_layout() -> None:
    assert SectionsRegistry().layout("fit") == (None, None)
    assert SectionsRegistry(None).steps == ()


def test_registry_is_immutable_and_independent_of_its_source() -> None:
    source = {"fit": (_figures, None)}
    registry = SectionsRegistry(source)
    source["serving"] = (_figures, None)
    assert registry.steps == ("fit",)
    with pytest.raises(TypeError):
        registry._layouts["serving"] = (_figures, None)


@pytest.mark.parametrize("layout", [(_figures,), [_figures, None], (_figures, "not callable")])
def test_malformed_layouts_are_rejected(layout) -> None:
    with pytest.raises(TypeError):
        SectionsRegistry({"fit": layout})
