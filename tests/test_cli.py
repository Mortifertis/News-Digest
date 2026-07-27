import sys

from app import cli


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
    monkeypatch.setattr(cli, "run_evaluation", lambda path: result)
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
