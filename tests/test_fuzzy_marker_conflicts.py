import json
from pathlib import Path

from app.evaluation.runner import run_evaluation

_LONG = (
    " Officials released extensive supporting details about the policy "
    "decision after a scheduled meeting and explained the economic context."
)


def _record(
    article_id: str,
    title: str,
    summary: str,
    story: str,
    url: str | None = None,
) -> dict[str, str]:
    return {
        "article_id": article_id,
        "expected_story_id": story,
        "language": "en",
        "source_id": article_id,
        "feed_id": "news",
        "title": title,
        "summary": summary + _LONG,
        "canonical_url": url or f"https://{article_id}.invalid/story",
        "published_at": f"2026-03-15T{9 + len(article_id):02d}:00:00Z",
    }


def _evaluate(tmp_path: Path, records: list[dict[str, str]]):
    dataset = tmp_path / "markers.jsonl"
    dataset.write_text(
        "".join(json.dumps(item) + "\n" for item in records),
        encoding="utf-8",
    )
    return run_evaluation(dataset)


def test_long_fuzzy_percentage_conflict_is_diagnostic(tmp_path: Path) -> None:
    result = _evaluate(tmp_path, [
        _record("one", "Central bank keeps rate at 4%", "Policy report",
                "one"),
        _record("two", "Central bank keeps rate at 4.5%", "Policy report",
                "two"),
    ])

    trace = result["decision_traces"][1]
    assert trace["decision_reason"] == "fuzzy_marker_conflict"
    assert trace["candidate_article_id"] is None
    assert trace["fuzzy_marker_evidence"][
        "conflicting_marker_categories"
    ] == ("percentage",)
    assert trace["fuzzy_marker_evidence"]["outcome"] == "conflict"


def test_generic_numbers_do_not_veto_long_fuzzy_match(tmp_path: Path) -> None:
    result = _evaluate(tmp_path, [
        _record("one", "Factory accident injures 3 people", "City report",
                "same"),
        _record("two", "Factory accident injures 4 people", "City report",
                "same"),
    ])

    trace = result["decision_traces"][1]
    assert trace["match_type"] == "fuzzy_title"
    assert trace["fuzzy_marker_evidence"]["differing_numbers"] == (
        "3", "4"
    )
    assert trace["fuzzy_marker_evidence"]["outcome"] == "compatible"


def test_reusable_url_marker_conflict_falls_through(tmp_path: Path) -> None:
    url = "https://example.invalid/live/economy"
    result = _evaluate(tmp_path, [
        _record("one", "Central bank rate remains 4%", "Policy meeting",
                "one", url),
        _record("two", "Central bank rate rises 4.5%", "Policy meeting",
                "two", url),
    ])

    trace = result["decision_traces"][1]
    guard = trace["reusable_url_guard"]
    assert guard["outcome"] == "rejected"
    assert guard["conflicting_marker_categories"] == ("percentage",)
    assert trace["decision_reason"] == "fuzzy_marker_conflict"
