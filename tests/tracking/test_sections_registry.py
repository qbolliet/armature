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
    registry = SectionsRegistry({"baci": (_figures, _sections), "serving": (None, _sections)})
    assert registry.layout("baci") == (_figures, _sections)
    assert registry.layout("serving") == (None, _sections)
    assert registry.layout("unknown") == (None, None)
    assert registry.steps == ("baci", "serving") and len(registry) == 2
    assert "baci" in registry and "unknown" not in registry and list(registry) == ["baci", "serving"]


def test_empty_registry_has_no_layout() -> None:
    assert SectionsRegistry().layout("baci") == (None, None)
    assert SectionsRegistry(None).steps == ()


def test_registry_is_immutable_and_independent_of_its_source() -> None:
    source = {"baci": (_figures, None)}
    registry = SectionsRegistry(source)
    source["serving"] = (_figures, None)
    assert registry.steps == ("baci",)
    with pytest.raises(TypeError):
        registry._layouts["serving"] = (_figures, None)


@pytest.mark.parametrize("layout", [(_figures,), [_figures, None], (_figures, "not callable")])
def test_malformed_layouts_are_rejected(layout) -> None:
    with pytest.raises(TypeError):
        SectionsRegistry({"baci": layout})
