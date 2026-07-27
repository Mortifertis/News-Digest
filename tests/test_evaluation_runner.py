import json

from app.evaluation.runner import (
    format_report,
    format_threshold_sweep,
    run_evaluation,
    run_threshold_sweep,
)


def test_runner_exercises_production_clustering(tmp_path) -> None:
    common = {
        "language": "en",
        "source_id": "wire-one",
        "feed_id": "top-news",
    }
    records = [
        {
            **common,
            "article_id": "correct-1",
            "expected_story_id": "correct",
            "title": "Council approves a new riverside flood barrier",
            "summary": "Councillors backed the flood barrier after engineers "
            "completed a review of the riverside construction plan.",
            "canonical_url": "https://one.invalid/barrier-plan",
            "published_at": "2026-07-20T09:00:00Z",
        },
        {
            **common,
            "source_id": "daily-two",
            "article_id": "correct-2",
            "expected_story_id": "correct",
            "title": "Riverside flood barrier wins council approval",
            "summary": "The flood defence plan was approved by councillors "
            "following an engineering review of the riverside project.",
            "canonical_url": "https://two.invalid/council-vote",
            "published_at": "2026-07-20T10:00:00Z",
        },
        {
            **common,
            "article_id": "merge-1",
            "expected_story_id": "harbour-east",
            "title": "Fire closes the eastern harbour cargo terminal",
            "summary": "Fire crews closed the eastern harbour terminal while "
            "they tackled a blaze beside the main cargo warehouse.",
            "canonical_url": "https://one.invalid/east-fire",
            "published_at": "2026-07-21T09:00:00Z",
        },
        {
            **common,
            "source_id": "daily-two",
            "article_id": "merge-2",
            "expected_story_id": "harbour-west",
            "title": "Fire closes the eastern harbour cargo terminal",
            "summary": "Fire crews closed the eastern harbour terminal while "
            "they tackled a blaze beside the main cargo warehouse.",
            "canonical_url": "https://two.invalid/west-fire",
            "published_at": "2026-07-21T11:00:00Z",
        },
        {
            **common,
            "article_id": "split-1",
            "expected_story_id": "court-case",
            "title": "Court resumes hearing in the long-running rail case",
            "summary": "Judges resumed the rail contract hearing and heard "
            "evidence from the former procurement director on Monday.",
            "canonical_url": "https://one.invalid/rail-hearing-one",
            "published_at": "2026-07-10T09:00:00Z",
        },
        {
            **common,
            "source_id": "daily-two",
            "article_id": "split-2",
            "expected_story_id": "court-case",
            "title": "Court resumes hearing in the long-running rail case",
            "summary": "Judges resumed the rail contract hearing and heard "
            "evidence from the former procurement director on Monday.",
            "canonical_url": "https://two.invalid/rail-hearing-two",
            "published_at": "2026-07-13T10:00:00Z",
        },
    ]
    path = tmp_path / "integration.jsonl"
    path.write_text(
        "".join(json.dumps(record) + "\n" for record in records),
        encoding="utf-8",
    )

    result = run_evaluation(path)

    assert result["articles"] == 6
    assert result["false_merges"] == 1
    assert result["false_splits"] == 1
    assert result["match_types"] == {
        "exact_hash": 1,
        "fuzzy_title": 1,
        "new_cluster": 4,
    }
    assert len(result["decision_traces"]) == 6
    fuzzy_trace = next(
        trace
        for trace in result["decision_traces"]
        if trace["match_type"] == "fuzzy_title"
    )
    assert fuzzy_trace["candidate_article_id"] == "correct-1"
    assert fuzzy_trace["rejection_reason"] == "fuzzy_accepted"
    assert fuzzy_trace["title_score"] is not None
    assert fuzzy_trace["full_text_score"] is not None


def test_format_report_handles_no_fuzzy_assignments() -> None:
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
        "match_types": {"new_cluster": 1},
        "similarity_scores": {
            "count": 0,
            "min": None,
            "max": None,
            "mean": None,
            "median": None,
            "buckets": {},
        },
        "error_clusters": [],
        "split_stories": [],
    }

    assert "count=0, no fuzzy assignments" in format_report(result)


def test_threshold_sweep_reports_each_threshold(tmp_path) -> None:
    record = {
        "article_id": "only",
        "expected_story_id": "story",
        "language": "en",
        "source_id": "wire",
        "feed_id": "news",
        "title": "Only benchmark article",
        "summary": "A single article is enough to exercise repeated runs.",
        "canonical_url": "https://example.invalid/only",
        "published_at": "2026-07-20T09:00:00Z",
    }
    path = tmp_path / "sweep.jsonl"
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")

    results = run_threshold_sweep(path, [60, 82])
    report = format_threshold_sweep(results)

    assert [result["threshold"] for result in results] == [60, 82]
    assert "Threshold  Precision" in report
    assert "60" in report
    assert "82" in report
