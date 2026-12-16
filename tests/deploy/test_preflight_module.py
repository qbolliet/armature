"""Pré-vol d'un déploiement sans DuckLake : variables, MLflow et S3, sans base de données."""

from __future__ import annotations

import http.server
import threading
from typing import Iterator

import pytest

from armature.deploy import preflight


@pytest.fixture
def mlflow_server(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Serveur HTTP local répondant à ``/health`` comme MLflow."""

    class _Health(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - nom imposé par la bibliothèque standard
            self.send_response(200 if self.path == "/health" else 404)
            self.end_headers()

        def log_message(self, *args: object) -> None:
            """Journal des requêtes désactivé."""

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Health)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    uri = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("MLFLOW_TRACKING_URI", uri)
    yield uri
    server.shutdown()
    server.server_close()


def test_every_check_passes(mlflow_server: str, s3_bucket: str, capsys: pytest.CaptureFixture[str]) -> None:
    failures = preflight.main(["--required=MLFLOW_TRACKING_URI", f"--s3-path=s3://{s3_bucket}/project", "--timeout=5"])
    output = capsys.readouterr().out
    assert failures == 0 and "3/3 contrôles réussis" in output
    # Aucune valeur affichée
    assert mlflow_server not in output


def test_failures_are_counted_and_named(
    monkeypatch: pytest.MonkeyPatch, aws_env: None, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("AWS_SESSION_TOKEN")
    failures = preflight.main(["--required=API_KEY MLFLOW_TRACKING_URI", "--s3-path=s3://bucket/project"])
    output = capsys.readouterr().out
    assert failures == 4 and "0/4 contrôles réussis" in output
    # Variable exigée par le stockage des registres, nommée avant le premier run
    assert "KO   S3 s3://bucket/project (AWS_SESSION_TOKEN absente)" in output


def test_an_unreachable_bucket_gives_the_error_type_only(mlflow_server: str, s3_bucket: str, capsys) -> None:
    assert preflight.main(["--s3-path=s3://another-bucket/project"]) == 1
    assert "KO   S3 s3://another-bucket/project (NoSuchBucket)" in capsys.readouterr().out


def test_s3_is_skipped_without_path(mlflow_server: str, capsys) -> None:
    assert preflight.main([]) == 0
    assert "SKIP S3" in capsys.readouterr().out
