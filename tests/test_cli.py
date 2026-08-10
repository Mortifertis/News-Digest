import argparse
import json
import sys

import pytest

from app import cli
from app.db.models import FetchRun


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("60", [60]),
        ("60,82,95", [60, 82, 95]),
        ("82,60", [82, 60]),
        ("60,82,60", [60, 82]),
    ],
)
def test_parse_threshold_sweep(value, expected) -> None:
    assert cli.parse_threshold_sweep(value) == expected


@pytest.mark.parametrize(
    "value",
    ["", "59", "96", "60,,82", "60, 82", "60,82 ", "abc", "60.5",
     ",60", "60,"],
)
def test_parse_threshold_sweep_rejects_invalid_values(value) -> None:
    with pytest.raises(argparse.ArgumentTypeError) as error:
        cli.parse_threshold_sweep(value)

    assert "threshold-sweep" in str(error.value)


def test_cluster_command_runs_clustering_once(monkeypatch, capsys) -> None:
    calls = 0

    def fake_run_cluster() -> int:
        nonlocal calls
        calls += 1
        return 7

    monkeypatch.setattr(cli, "run_cluster", fake_run_cluster)
    monkeypatch.setattr(sys, "argv", ["morti-news-digest", "cluster"])

    cli.main()

    assert calls == 1
    assert capsys.readouterr().out == "Clustered 7 articles.\n"


def test_refetch_uses_fetch_clustering_when_new_articles_exist(
    monkeypatch,
) -> None:
    calls = []

    def fake_run_fetch() -> int:
        calls.append("fetch")
        return 2

    monkeypatch.setattr(
        cli, "auto_cluster_after_fetch_enabled", lambda: True
    )
    monkeypatch.setattr(cli, "run_fetch", fake_run_fetch)
    monkeypatch.setattr(
        cli, "run_cluster", lambda: calls.append("cluster") or 3
    )
    monkeypatch.setattr(cli, "run_stats", lambda: calls.append("stats"))

    cli.run_refetch()

    assert calls == ["fetch", "stats"]


def test_refetch_clusters_when_fetch_finds_no_new_articles(
    monkeypatch,
) -> None:
    calls = []

    monkeypatch.setattr(
        cli, "auto_cluster_after_fetch_enabled", lambda: True
    )
    monkeypatch.setattr(
        cli, "run_fetch", lambda: calls.append("fetch") or 0
    )
    monkeypatch.setattr(
        cli, "run_cluster", lambda: calls.append("cluster") or 3
    )
    monkeypatch.setattr(cli, "run_stats", lambda: calls.append("stats"))

    cli.run_refetch()

    assert calls == ["fetch", "cluster", "stats"]


@pytest.mark.parametrize("new_articles", [0, 2])
def test_refetch_clusters_when_auto_clustering_is_disabled(
    monkeypatch, new_articles
) -> None:
    calls = []

    monkeypatch.setattr(
        cli, "auto_cluster_after_fetch_enabled", lambda: False
    )
    monkeypatch.setattr(
        cli,
        "run_fetch",
        lambda: calls.append("fetch") or new_articles,
    )
    monkeypatch.setattr(
        cli, "run_cluster", lambda: calls.append("cluster") or 3
    )
    monkeypatch.setattr(cli, "run_stats", lambda: calls.append("stats"))

    cli.run_refetch()

    assert calls == ["fetch", "cluster", "stats"]


def test_no_enabled_feeds_summary_has_actionable_hint(capsys) -> None:
    run = FetchRun(
        id=1,
        status="no_enabled_feeds",
        total_feeds=0,
        successful_feeds=0,
        failed_feeds=0,
        total_new_articles=0,
        total_skipped_articles=0,
        total_entries=0,
    )

    cli.print_run_summary(run)

    output = capsys.readouterr().out
    assert "No enabled feeds" in output
    assert "/sources" in output
    assert 'python -m app.cli enable-feed "<feed title>"' in output


def test_evaluate_clustering_command(monkeypatch, capsys, tmp_path) -> None:
    dataset = tmp_path / "golden.jsonl"
    result = {
        "articles": 2,
        "expected_stories": 1,
        "predicted_clusters": 1,
        "pairwise_precision": 1.0,
        "pairwise_recall": 1.0,
        "pairwise_f1": 1.0,
        "false_merges": 0,
        "false_splits": 0,
        "false_merge_rate": 0.0,
        "by_language": {},
        "similarity_scores": {
            "count": 2,
            "min": 90.0,
            "max": 100.0,
            "mean": 95.0,
            "median": 95.0,
            "buckets": {"90-99": 1, "100": 1},
        },
        "match_types": {"fuzzy_title": 2},
        "score_distributions": {},
        "error_clusters": [],
        "split_stories": [],
    }
    monkeypatch.setattr(
        cli, "run_evaluation", lambda path, case_scope: result
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "morti-news-digest",
            "evaluate-clustering",
            "--dataset",
            str(dataset),
        ],
    )

    cli.main()

    output = capsys.readouterr().out
    assert "Articles: 2" in output
    assert "Pairwise precision: 1.000" in output


def test_evaluation_outputs_are_machine_readable(
    monkeypatch, capsys, tmp_path
) -> None:
    dataset = tmp_path / "input.jsonl"
    dataset.write_text("unused\n", encoding="utf-8")
    trace = {
        "article_id": "article-1",
        "decision": "new_cluster",
        "decision_reason": "no_candidate_in_window",
        "match_type": "new_cluster",
        "candidate_cluster_id": None,
        "candidate_article_id": None,
        "title_score": None,
        "full_text_score": None,
        "final_score": None,
        "threshold": 82,
        "time_delta_hours": None,
        "text_length": 120,
    }
    result = {
        "articles": 1,
        "expected_stories": 1,
        "predicted_clusters": 1,
        "pairwise_precision": 1.0,
        "pairwise_recall": 1.0,
        "pairwise_f1": 1.0,
        "false_merges": 0,
        "false_splits": 0,
        "false_merge_rate": 0.0,
        "by_language": {},
        "by_scenario": {},
        "similarity_scores": {
            "count": 0,
            "min": None,
            "max": None,
            "mean": None,
            "median": None,
            "buckets": {},
        },
        "match_types": {"new_cluster": 1},
        "error_clusters": [],
        "split_stories": [],
        "thresholds": {"default": 82, "en": 82, "fr": 82, "ru": 82},
        "decision_traces": [trace],
    }
    monkeypatch.setattr(
        cli, "run_evaluation", lambda path, case_scope: dict(result)
    )
    trace_path = tmp_path / "nested" / "traces.jsonl"
    report_path = tmp_path / "other" / "report.json"
    argv = [
        "morti-news-digest",
        "evaluate-clustering",
        "--dataset",
        str(dataset),
        "--trace-output",
        str(trace_path),
        "--json-output",
        str(report_path),
    ]
    monkeypatch.setattr(sys, "argv", argv)

    cli.main()
    first_trace_content = trace_path.read_text(encoding="utf-8")
    monkeypatch.setattr(sys, "argv", argv)
    cli.main()

    lines = trace_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0]) == trace
    assert "rejection_reason" not in json.loads(lines[0])
    assert trace_path.read_text(encoding="utf-8") == first_trace_content
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["dataset"] == str(dataset)
    assert report["thresholds"]["default"] == 82
    assert "decision_traces" not in report
    assert "error_clusters" not in report
    output = capsys.readouterr().out
    assert "Decision traces: 1 written to" in output
    assert '"article_id"' not in output


def test_sweep_trace_output_is_rejected(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "morti-news-digest",
            "evaluate-clustering",
            "--dataset",
            str(tmp_path / "input.jsonl"),
            "--threshold-sweep",
            "60,82",
            "--trace-output",
            str(tmp_path / "traces.jsonl"),
        ],
    )

    with pytest.raises(SystemExit):
        cli.main()


def test_invalid_case_scope_is_rejected(monkeypatch) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "morti-news-digest",
            "evaluate-clustering",
            "--case-scope",
            "invalid",
        ],
    )

    with pytest.raises(SystemExit):
        cli.main()


def test_sweep_json_output_preserves_order(
    monkeypatch, capsys, tmp_path
) -> None:
    results = [
        {
            "threshold": value,
            "articles": 2,
            "pairwise_precision": 1.0,
            "pairwise_recall": 1.0,
            "pairwise_f1": 1.0,
            "false_merges": 0,
            "false_splits": 0,
            "decision_traces": [{"not": "exported"}],
        }
        for value in (82, 60)
    ]
    monkeypatch.setattr(
        cli,
        "run_threshold_sweep",
        lambda path, values, case_scope: results,
    )
    output_path = tmp_path / "nested" / "sweep.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "morti-news-digest",
            "evaluate-clustering",
            "--dataset",
            str(tmp_path / "input.jsonl"),
            "--threshold-sweep",
            "82,60,82",
            "--json-output",
            str(output_path),
        ],
    )

    cli.main()

    report = json.loads(output_path.read_text(encoding="utf-8"))
    sweep = report["threshold_sweep"]
    assert [item["threshold"] for item in sweep] == [82, 60]
    assert all("decision_traces" not in item for item in sweep)
    assert "Threshold  Precision" in capsys.readouterr().out


def quality_report():
    return {
        "articles": 1,
        "expected_stories": 1,
        "predicted_clusters": 1,
        "pairwise_precision": 1.0,
        "pairwise_recall": 1.0,
        "pairwise_f1": 1.0,
        "false_merges": 0,
        "false_splits": 0,
        "false_merge_rate": 0.0,
        "case_scope_resolved": "global",
        "case_count": 1,
        "by_language": {},
        "by_scenario": {
            "near_duplicate_smoke": {
                "articles": 1,
                "expected_stories": 1,
                "expected_pairs": 0,
                "predicted_pairs": 0,
                "pairwise_precision": 1.0,
                "pairwise_recall": 1.0,
                "pairwise_f1": 1.0,
                "false_merges": 0,
                "false_splits": 0,
            },
        },
        "similarity_scores": {"count": 0, "buckets": {}},
        "match_types": {"new_cluster": 1},
        "error_clusters": [],
        "split_stories": [],
        "decision_traces": [{"not": "exported"}],
    }


def test_check_clustering_quality_command_passes(
    monkeypatch, capsys, tmp_path
) -> None:
    monkeypatch.setattr(
        cli, "run_evaluation", lambda path, case_scope: quality_report()
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "morti-news-digest",
            "check-clustering-quality",
            "--dataset",
            str(tmp_path / "input.jsonl"),
            "--quality-profile",
            "smoke",
        ],
    )

    cli.main()

    assert "Quality gate passed: smoke" in capsys.readouterr().out


def test_check_clustering_quality_command_fails(
    monkeypatch, capsys, tmp_path
) -> None:
    report = quality_report()
    report["pairwise_precision"] = 0.5
    monkeypatch.setattr(cli, "run_evaluation", lambda path, case_scope: report)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "morti-news-digest",
            "check-clustering-quality",
            "--dataset",
            str(tmp_path / "input.jsonl"),
            "--quality-profile",
            "smoke",
        ],
    )

    with pytest.raises(SystemExit) as error:
        cli.main()

    assert error.value.code == 1
    assert "Quality gate failed: smoke" in capsys.readouterr().out


def test_check_clustering_quality_json_output(
    monkeypatch, tmp_path
) -> None:
    output_path = tmp_path / "quality.json"
    monkeypatch.setattr(
        cli, "run_evaluation", lambda path, case_scope: quality_report()
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "morti-news-digest",
            "check-clustering-quality",
            "--dataset",
            str(tmp_path / "input.jsonl"),
            "--quality-profile",
            "smoke",
            "--json-output",
            str(output_path),
        ],
    )

    cli.main()

    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert payload["quality_gate"]["passed"] is True
    assert "decision_traces" not in payload["report"]


@pytest.mark.parametrize(
    "argv",
    [
        ["morti-news-digest", "check-clustering-quality", "--dataset", "x"],
        [
            "morti-news-digest",
            "check-clustering-quality",
            "--dataset",
            "x",
            "--quality-profile",
            "unknown",
        ],
        [
            "morti-news-digest",
            "check-clustering-quality",
            "--quality-profile",
            "smoke",
        ],
    ],
)
def test_check_clustering_quality_parser_errors(monkeypatch, argv) -> None:
    monkeypatch.setattr(sys, "argv", argv)

    with pytest.raises(SystemExit):
        cli.main()
