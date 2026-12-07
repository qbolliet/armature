"""Rapport HTML autonome : figures et plotly.js, tables tronquées, échappement."""

from __future__ import annotations

import pandas as pd
import pytest

from armature.tracking.report import Check, RunReport, Section, Units, build_report


def _report(sections) -> RunReport:
    return build_report(
        "fit_model_E2017",
        metrics={"fit/r_squared": 0.42},
        checks=[Check("fit/r_squared", ">=", 0.5, "warning", "R² du modèle")],
        units=Units(1, 1, 0),
        key_figures=["212 M observations"],
        sections=sections,
        context={"workflow_id": "wf-1"},
    )


def test_page_is_self_contained_and_lists_verdict_checks_and_key_figures() -> None:
    page = _report([]).to_html()
    assert page.startswith("<!doctype html>") and page.rstrip().endswith("</html>")
    assert "⚠️ fit_model_E2017 — avertissement" in page
    assert "R² du modèle" in page and "212 M observations" in page and "wf-1" in page
    # Aucune ressource externe : ni script ni feuille de style distants
    assert "src=" not in page and "<link" not in page


def test_tables_are_truncated_to_max_table_rows() -> None:
    table = pd.DataFrame({"région": [f"P{i}" for i in range(120)], "sigma": range(120)})
    page = _report([Section("Qualité", tables={"σ̂ par région": table})]).to_html(max_table_rows=10)
    assert "P9<" in page and "P10<" not in page
    assert "110 ligne(s) non affichée(s)" in page


def test_text_is_html_escaped() -> None:
    page = _report([Section("<script>x</script>", notes=["a < b"])]).to_html()
    assert "<script>x</script>" not in page and "&lt;script&gt;" in page and "a &lt; b" in page


def test_unknown_plotly_js_mode_is_rejected() -> None:
    with pytest.raises(ValueError, match="plotly_js"):
        _report([]).to_html(plotly_js="file")


class _Figure:
    """Figure factice : enregistre le mode d'inclusion de plotly.js demandé."""

    def __init__(self, name: str) -> None:
        self.name, self.calls = name, []

    def to_html(self, full_html: bool, include_plotlyjs) -> str:
        self.calls.append(include_plotlyjs)
        return f"<div>figure {self.name}</div>"


@pytest.mark.parametrize(("mode", "first"), [("inline", True), ("cdn", "cdn")])
def test_plotly_js_is_embedded_once_by_the_first_figure(mode: str, first) -> None:
    figs = [_Figure("a"), _Figure("b"), _Figure("c")]
    page = _report([Section("Un", figures=figs[:2]), Section("Deux", figures=figs[2:])]).to_html(plotly_js=mode)
    assert [f.calls for f in figs] == [[first], [False], [False]]
    assert all(f"figure {f.name}" in page for f in figs)

