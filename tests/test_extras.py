"""Le cœur du paquet fonctionne sans les extras ``ducklake`` et ``downloads``.

Les paquets de ces extras sont rendus introuvables dans un processus séparé : le contrôle
vaut donc aussi dans un environnement où ils sont installés.
"""

from __future__ import annotations

import configparser
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from armature.extras import requires_extra
from armature.runtime import workflow_run_id

ROOT = Path(__file__).resolve().parents[1]

# Paquets installés par les seuls extras `ducklake` et `downloads`
OPTIONAL_PACKAGES = ("duckdb", "dt_ducklake_manager", "psycopg2", "pytz", "statflows")
# Modules du paquet qui demandent l'un de ces extras (les mêmes que dans `.importlinter`)
OPTIONAL_MODULES = (
    "armature.ducklake",
    "armature.serving",
    "armature.steps.downloads",
    "armature.steps.maintenance",
    "armature.steps.serving",
    "armature.kedro.client_dataset",
    "armature.kedro.datasets",
    "armature.kedro.pipelines.maintenance",
)
# Fichiers copiés tels quels dans un chart, jamais importés par le paquet
CHART_FILES = "armature.chart_files"
# Modules qui demandent un autre extra (`mlflow`, `docs`)
OTHER_MODULES = (
    CHART_FILES,
    "armature.docs_site",
    "armature.kedro.mlflow_datasets",
    "armature.kedro.mlflow_hook",
    "armature.kedro.settings",
)

# En-tête des processus de contrôle : paquets optionnels introuvables
_BLOCK = f"""
import sys

class _Absent:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in {OPTIONAL_PACKAGES!r}:
            raise ModuleNotFoundError(f"No module named {{name!r}}", name=name)

sys.meta_path.insert(0, _Absent())
"""


def _python(code: str) -> str:
    """Exécute du code sans les paquets optionnels et renvoie sa sortie."""
    completed = subprocess.run(
        [sys.executable, "-c", _BLOCK + textwrap.dedent(code)],
        capture_output=True, text=True, encoding="utf-8", timeout=300, check=False, cwd=ROOT,
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout


def _is_under(name: str, parents: tuple[str, ...]) -> bool:
    return any(name == parent or name.startswith(parent + ".") for parent in parents)


def core_modules() -> list[str]:
    """Modules du paquet utilisables sans aucun extra."""
    names = []
    for path in sorted((ROOT / "armature").rglob("*.py")):
        parts = path.relative_to(ROOT).with_suffix("").parts
        name = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        if not _is_under(name, OPTIONAL_MODULES + OTHER_MODULES) and parts[-1] != "__main__":
            names.append(name)
    return names


def test_the_core_imports_without_the_extras_nor_their_modules() -> None:
    modules = core_modules()
    # Garde-fou : la liste est calculée, une erreur de calcul la viderait sans bruit
    assert {"armature.cli", "armature.kedro.cli", "armature.kedro.nodes", "armature.steps"} <= set(modules)
    output = _python(f"""
        import importlib
        for name in {modules!r}:
            importlib.import_module(name)
        print(*[name for name in sys.modules if name.startswith("armature")], sep="\\n")
    """)
    loaded = output.split()
    assert [name for name in loaded if _is_under(name, OPTIONAL_MODULES)] == []


def test_the_import_contract_covers_every_module() -> None:
    parser = configparser.ConfigParser()
    parser.read(ROOT / ".importlinter", encoding="utf-8")
    contract = parser["importlinter:contract:core-without-extras"]
    names = {key: contract[key].split() for key in ("source_modules", "forbidden_modules")}
    # Un module nouveau doit être rangé : dans le cœur, ou parmi ceux d'un extra
    expected = {*core_modules(), *OTHER_MODULES} - {CHART_FILES}
    assert {name.removesuffix(".*") for name in names["source_modules"]} == expected
    assert {name.removesuffix(".*") for name in names["forbidden_modules"]} == {*OPTIONAL_MODULES, *OPTIONAL_PACKAGES}


def test_the_lazy_attributes_stay_available() -> None:
    # Chemins historiques : importables sans extra, résolus au premier usage
    output = _python("""
        from armature.steps import run_maintenance
        from armature.kedro.datasets import FreshnessRegistryDataset
        from armature.kedro.registry_dataset import FreshnessRegistryDataset as core
        print(run_maintenance.__module__, FreshnessRegistryDataset is core)
    """)
    assert output.split() == ["armature.steps.maintenance", "True"]


@pytest.mark.parametrize(
    ("code", "extra"),
    [
        ("from armature.kedro.datasets import ClientFactoryDataset", "downloads"),
        ("import armature.steps.downloads", "downloads"),
        ("""
         from armature.ducklake import DuckLakeLocation, build_connector
         build_connector(DuckLakeLocation("d", "d", "s", "b", "p"), {}, {})
         """, "ducklake"),
        ("""
         from armature.kedro.datasets import DuckLakeTableDataset
         location = dict(dbname="d", catalog_alias="d", schema="s", bucket="b", data_path="p")
         DuckLakeTableDataset(location=location, credentials={"file_root": "unused"}).load().exists()
         """, "ducklake"),
    ],
    ids=["client-dataset", "download-step", "connector", "table-dataset"],
)
def test_a_missing_extra_is_named(code: str, extra: str) -> None:
    body = textwrap.indent(textwrap.dedent(code).strip(), "    ")
    output = _python(f"try:\n{body}\nexcept ImportError as exc:\n    print(type(exc).__name__, exc)\n")
    # Jamais `ModuleNotFoundError`, que Kedro masque en résolvant la classe d'un dataset
    assert output.startswith("ImportError ") and f"armature[{extra}]" in output


def test_a_catalog_names_the_missing_extra() -> None:
    output = _python("""
        from kedro.io import DataCatalog
        try:
            DataCatalog.from_config({"client": {"type": "armature.kedro.datasets.ClientFactoryDataset", "factory": "x"}}).get("client")
        except Exception as exc:
            print(exc)
    """)
    assert "armature[downloads]" in output


def test_imports_of_an_installed_extra_go_through() -> None:
    with requires_extra("ducklake"):
        import json
    assert json.loads("1") == 1


def test_workflow_run_id() -> None:
    assert workflow_run_id({"WORKFLOW_ID": "wf-7"}) == "wf-7"
    assert workflow_run_id({"WORKFLOW_ID": ""}) is None
