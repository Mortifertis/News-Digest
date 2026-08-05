from pathlib import Path

from app import cli
from app.evaluation.real_data_review import RealReviewManifest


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
