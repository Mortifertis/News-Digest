import csv
import json
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import cli
from app.db.models import Base
from app.evaluation.real_data_review import RealReviewManifest
from tests.test_real_data_review import _article


def test_export_real_review_cli_prints_snapshot_paths(monkeypatch, capsys):
    output_dir = Path("local/real_reviews/test-batch")
    manifest = RealReviewManifest(
        schema_version=1,
        snapshot_id="real-test",
        generated_at="2026-01-01T00:00:00Z",
        code_revision=None,
        selection={},
        clustering_settings={},
        article_count=2,
        cluster_count=2,
        source_count=1,
        language_counts={"en": 2},
        earliest_article_at="2026-01-01T00:00:00Z",
        latest_article_at="2026-01-01T01:00:00Z",
        articles_sha256="a",
        near_misses_sha256="b",
    )

    class DummySession:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

    monkeypatch.setattr(cli, "SessionLocal", DummySession)
    monkeypatch.setattr(cli, "select_real_review_articles", lambda *a, **k: ())
    monkeypatch.setattr(cli, "write_snapshot", lambda *a, **k: manifest)
    monkeypatch.setattr(
        "sys.argv",
        [
            "app.cli",
            "export-real-clustering-review",
            "--output-dir",
            str(output_dir),
        ],
    )

    cli.main()

    captured = capsys.readouterr().out
    assert "Real clustering review snapshot written" in captured
    assert "articles=2 clusters=2 sources=1" in captured


def test_compile_real_review_cli_prints_manifest(monkeypatch, capsys):
    monkeypatch.setattr(
        cli,
        "compile_real_benchmark",
        lambda *a, **k: {
            "labeled_article_count": 2,
            "expected_story_count": 2,
        },
    )
    monkeypatch.setattr(
        "sys.argv",
        [
            "app.cli",
            "compile-real-clustering-benchmark",
            "--snapshot-dir",
            "local/real_reviews/test-batch",
            "--output",
            "local/real_reviews/test-batch/bench.jsonl",
        ],
    )

    cli.main()

    assert "labeled=2 stories=2" in capsys.readouterr().out


def test_file_backed_cli_workflow_end_to_end(tmp_path) -> None:
    database = tmp_path / "review.db"
    engine = create_engine(f"sqlite:///{database}")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        _article(session, "first-real-story")
        _article(session, "second-real-story")
    engine.dispose()

    snapshot = tmp_path / "snapshot"
    benchmark = tmp_path / "real_benchmark.jsonl"
    report = tmp_path / "report.json"
    environment = os.environ.copy()
    environment["DATABASE_URL"] = f"sqlite:///{database}"

    def run_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "app.cli", *arguments],
            check=True,
            capture_output=True,
            text=True,
            env=environment,
        )

    run_cli(
        "export-real-clustering-review",
        "--output-dir",
        str(snapshot),
        "--latest-articles",
        "2",
        "--max-articles",
        "2",
        "--languages",
        "en",
    )
    assert {
        "articles.jsonl",
        "labels.tsv",
        "manifest.json",
        "near_misses.jsonl",
        "review.html",
    }.issubset(path.name for path in snapshot.iterdir())

    labels_path = snapshot / "labels.tsv"
    with labels_path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle, delimiter="\t"))
    for index, row in enumerate(rows[1:], start=1):
        row[6] = "labeled"
        row[7] = f"manual-story-{index}"
    with labels_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(rows[0])
        writer.writerows(reversed(rows[1:]))

    run_cli(
        "compile-real-clustering-benchmark",
        "--snapshot-dir",
        str(snapshot),
        "--output",
        str(benchmark),
    )
    run_cli(
        "evaluate-clustering",
        "--dataset",
        str(benchmark),
        "--case-scope",
        "global",
        "--json-output",
        str(report),
    )

    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["case_scope_resolved"] == "global"
    assert len(benchmark.read_text(encoding="utf-8").splitlines()) == 2
