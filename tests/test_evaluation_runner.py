import json

import pytest

from app.evaluation.runner import (
    format_report,
    format_threshold_sweep,
    run_evaluation,
    run_threshold_sweep,
)


def _write_records(tmp_path, records):
    path = tmp_path / "cases.jsonl"
    path.write_text(
        "".join(json.dumps(record) + "\n" for record in records),
        encoding="utf-8",
    )
    return path


def _case_record(article_id, story_id, case_id="case-a"):
    record = {
        "article_id": article_id,
        "expected_story_id": story_id,
        "language": "en",
        "source_id": f"source-{article_id}",
        "feed_id": "news",
        "title": "Council approves the central station project",
        "summary": "The council approved the central station project after "
        "a detailed public meeting and an engineering review.",
        "canonical_url": f"https://{article_id}.invalid/article",
        "published_at": "2026-07-20T09:00:00Z",
    }
    if case_id is not None:
        record["case_id"] = case_id
    return record


def test_case_scope_resolution_and_cross_case_isolation(tmp_path) -> None:
    records = [
        _case_record("one", "story-one", "case-a"),
        _case_record("two", "story-two", "case-b"),
    ]
    path = _write_records(tmp_path, records)

    automatic = run_evaluation(path)
    global_result = run_evaluation(path, case_scope="global")
    isolated = run_evaluation(path, case_scope="isolated")

    assert automatic["case_scope_resolved"] == "isolated"
    assert isolated["case_count"] == 2
    assert isolated["false_merges"] == 0
    assert global_result["case_scope_resolved"] == "global"
    assert global_result["case_count"] == 2
    assert global_result["false_merges"] == 1
    assert isolated["decision_traces"] == run_evaluation(
        path, case_scope="isolated"
    )["decision_traces"]
    assert [trace["evaluation_record_index"] for trace in isolated[
        "decision_traces"
    ]] == [0, 1]
    assert [trace["evaluation_case_id"] for trace in isolated[
        "decision_traces"
    ]] == ["case-a", "case-b"]


def test_case_scope_without_case_ids(tmp_path) -> None:
    path = _write_records(
        tmp_path, [_case_record("one", "story-one", None)]
    )

    assert run_evaluation(path)["case_scope_resolved"] == "global"
    assert run_evaluation(
        path, case_scope="global"
    )["case_scope_resolved"] == "global"
    with pytest.raises(ValueError, match="requires case_id"):
        run_evaluation(path, case_scope="isolated")


@pytest.mark.parametrize("case_id", [None, 7, "", "   "])
def test_invalid_case_ids_are_rejected(tmp_path, case_id) -> None:
    record = _case_record("one", "story-one")
    record["case_id"] = case_id

    with pytest.raises(ValueError, match="case_id"):
        run_evaluation(_write_records(tmp_path, [record]))


def test_partial_cases_and_cross_case_stories_are_rejected(tmp_path) -> None:
    partial = [
        _case_record("one", "story-one", "case-a"),
        _case_record("two", "story-two", None),
    ]
    with pytest.raises(ValueError, match="every record or none"):
        run_evaluation(_write_records(tmp_path, partial))

    crossed = [
        _case_record("one", "shared", "case-a"),
        _case_record("two", "shared", "case-b"),
    ]
    with pytest.raises(ValueError, match="multiple case_id"):
        run_evaluation(_write_records(tmp_path, crossed))


def test_isolation_keeps_competing_stories_in_one_case(tmp_path) -> None:
    path = _write_records(
        tmp_path,
        [
            _case_record("one", "story-one"),
            _case_record("two", "story-two"),
        ],
    )

    result = run_evaluation(path, case_scope="isolated")

    assert result["case_count"] == 1
    assert result["false_merges"] == 1
    assert result["error_clusters"][0]["expected_story_ids"] == [
        "story-one",
        "story-two",
    ]
    assert result["error_clusters"][0][
        "predicted_cluster_id"
    ].startswith("case-a:")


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
    assert fuzzy_trace["decision_reason"] == "fuzzy_accepted"
    assert "rejection_reason" not in fuzzy_trace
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


def test_threshold_sweep_changes_clustering_result(tmp_path) -> None:
    common = {
        "expected_story_id": "story",
        "language": "en",
        "source_id": "wire",
        "feed_id": "news",
        "summary": "Officials approved the riverside flood barrier after "
        "engineers completed a detailed safety review of the construction "
        "plan and its environmental impact on nearby homes.",
    }
    records = [
        {
            **common,
            "article_id": "one",
            "title": "Council approves riverside flood barrier plan",
            "canonical_url": "https://one.invalid/barrier",
            "published_at": "2026-07-20T09:00:00Z",
        },
        {
            **common,
            "article_id": "two",
            "title": "Riverside barrier project wins approval from council",
            "summary": "Officials approved the riverside flood barrier "
            "after engineers completed a detailed review of the construction "
            "project and impact on nearby homes, with work starting next "
            "year.",
            "canonical_url": "https://two.invalid/project",
            "published_at": "2026-07-20T10:00:00Z",
        },
    ]
    path = tmp_path / "sweep.jsonl"
    path.write_text(
        "".join(json.dumps(record) + "\n" for record in records),
        encoding="utf-8",
    )

    results = run_threshold_sweep(path, [70, 90])
    report = format_threshold_sweep(results)

    assert [result["threshold"] for result in results] == [70, 90]
    assert [result["articles"] for result in results] == [2, 2]
    assert results[0]["predicted_clusters"] == 1
    assert results[1]["predicted_clusters"] == 2
    assert results[0]["pairwise_recall"] > results[1]["pairwise_recall"]
    assert "Threshold  Precision" in report
    assert "70" in report
    assert "90" in report


def test_evaluation_reports_actual_threshold_settings(tmp_path) -> None:
    record = {
        "article_id": "only",
        "expected_story_id": "story",
        "language": "en",
        "source_id": "wire",
        "feed_id": "news",
        "title": "Only benchmark article",
        "summary": "A sufficiently descriptive benchmark article summary.",
        "canonical_url": "https://example.invalid/only",
        "published_at": "2026-07-20T09:00:00Z",
    }
    path = tmp_path / "settings.jsonl"
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")

    result = run_evaluation(
        path, setting_overrides={"fuzzy_threshold_en": 91}
    )

    assert result["thresholds"] == {
        "default": 82,
        "en": 91,
        "fr": 82,
        "ru": 82,
    }
