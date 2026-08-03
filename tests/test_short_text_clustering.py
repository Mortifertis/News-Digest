import json
from pathlib import Path

import pytest

from app.evaluation.runner import run_evaluation
from app.services.deduplicator import SHORT_TEXT_MARKER_SCORE_FLOOR


def _evaluate(tmp_path: Path, records: list[dict[str, str]]):
    path = tmp_path / "short.jsonl"
    path.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n"
                for record in records),
        encoding="utf-8",
    )
    return run_evaluation(path)


def _record(
    article_id: str,
    title: str,
    summary: str,
    language: str,
    published_at: str,
    story: str = "story",
) -> dict[str, str]:
    return {
        "article_id": article_id,
        "expected_story_id": story,
        "language": language,
        "source_id": f"source-{article_id}",
        "feed_id": "news",
        "title": title,
        "summary": summary,
        "canonical_url": f"https://{article_id}.invalid/news",
        "published_at": published_at,
    }


@pytest.mark.parametrize(
    ("language", "first_title", "second_title", "anchor"),
    [
        (
            "en",
            "Update 2026 Q2: unemployment rises to 4.6%",
            "Jobless rate climbs during second quarter",
            "jobless",
        ),
        (
            "fr",
            "Chômage en hausse au deuxième trimestre",
            "Le nombre de chômeurs monte au T2",
            "emploi",
        ),
        (
            "ru",
            "Безработица выросла во втором квартале",
            "Число безработных увеличилось во 2 квартале",
            "безра",
        ),
    ],
)
def test_marker_supported_matches_supported_languages(
    tmp_path: Path,
    language: str,
    first_title: str,
    second_title: str,
    anchor: str,
) -> None:
    result = _evaluate(tmp_path, [
        _record("one", first_title, "Jobs report emploi рынок.", language,
                "2026-07-20T09:00:00Z"),
        _record("two", second_title, "emploi рынок", language,
                "2026-07-20T10:00:00Z"),
    ])

    trace = result["decision_traces"][1]
    evidence = trace["short_text_evidence"]
    assert trace["match_type"] == "short_title"
    assert evidence["acceptance_mode"] == "marker_supported"
    assert evidence["effective_threshold"] == SHORT_TEXT_MARKER_SCORE_FLOOR
    assert "quarter:q2" in evidence["shared_markers"]
    assert any(anchor in value for value in evidence["shared_anchors"])


def test_same_time_high_title_match_has_unambiguous_trace(
    tmp_path: Path,
) -> None:
    title = "Harbor market closes after major fire"
    result = _evaluate(tmp_path, [
        _record("one", title, "", "en", "2026-07-20T09:00:00Z"),
        _record("two", f"{title.upper()} TODAY", "", "en",
                "2026-07-20T09:00:00Z"),
    ])

    trace = result["decision_traces"][1]
    evidence = trace["short_text_evidence"]
    assert trace["match_type"] == "short_title"
    assert trace["time_delta_hours"] == 0
    assert evidence["acceptance_mode"] == "high_title"
    assert evidence["effective_threshold"] == evidence[
        "high_title_threshold"
    ]
    assert evidence["rejection_reasons"] == ()


@pytest.mark.parametrize(
    ("first", "second", "category"),
    [
        ("Q1 unemployment report rises", "Q2 unemployment report rises",
         "quarter"),
        ("2025 unemployment report rises", "2026 unemployment report rises",
         "year"),
        ("Unemployment rises 4.6% today", "Unemployment rises 8.2% today",
         "percentage"),
    ],
)
def test_marker_conflict_preserves_best_rejected_trace(
    tmp_path: Path,
    first: str,
    second: str,
    category: str,
) -> None:
    result = _evaluate(tmp_path, [
        _record("one", first, "market employment", "en",
                "2026-07-20T09:00:00Z", "one"),
        _record("two", second, "market employment", "en",
                "2026-07-20T10:00:00Z", "two"),
    ])

    trace = result["decision_traces"][1]
    evidence = trace["short_text_evidence"]
    assert trace["match_type"] == "new_cluster"
    assert trace["candidate_article_id"] is None
    assert evidence["candidate_article_id"] == "one"
    assert evidence["conflicting_marker_categories"] == (category,)
    assert "marker_conflict" in evidence["rejection_reasons"]
    assert evidence["outcome"] == "rejected"


def test_generic_and_informative_short_exact_hash_contract(
    tmp_path: Path,
) -> None:
    generic = _evaluate(tmp_path, [
        _record("one", "Breaking", "", "en",
                "2026-07-20T09:00:00Z", "one"),
        _record("two", "Breaking", "", "en",
                "2026-07-20T10:00:00Z", "two"),
    ])
    informative = _evaluate(tmp_path, [
        _record("one", "Central bank cuts interest rate", "", "en",
                "2026-07-20T09:00:00Z"),
        _record("two", "Central bank cuts interest rate", "", "en",
                "2026-07-20T10:00:00Z"),
    ])

    assert generic["match_types"] == {"new_cluster": 2}
    assert informative["match_types"] == {
        "exact_hash": 1,
        "new_cluster": 1,
    }


def test_identical_meaningful_titles_use_high_title(tmp_path: Path) -> None:
    title = "Central bank announces major policy decision"
    result = _evaluate(tmp_path, [
        _record("one", title, "First distinct summary", "en",
                "2026-07-20T09:00:00Z"),
        _record("two", title, "Second unrelated summary", "en",
                "2026-07-20T10:00:00Z"),
    ])

    trace = result["decision_traces"][1]
    assert trace["match_type"] == "short_title"
    assert trace["short_text_evidence"]["acceptance_mode"] == "high_title"


def test_rejected_short_candidate_has_no_effective_threshold(
    tmp_path: Path,
) -> None:
    result = _evaluate(tmp_path, [
        _record("one", "2026 unemployment report", "market employment",
                "en", "2026-07-20T09:00:00Z", "one"),
        _record("two", "2026 oil production report", "market employment",
                "en", "2026-07-20T10:00:00Z", "two"),
    ])

    evidence = result["decision_traces"][1]["short_text_evidence"]
    assert evidence["outcome"] == "rejected"
    assert evidence["effective_threshold"] is None
    assert evidence["shared_markers"] == ("year:2026",)
