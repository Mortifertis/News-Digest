from app.db.models import Article
from app.services.content_evidence import (
    EventMarkers,
    MarkerCategory,
    compare_event_markers,
    evaluate_short_content_quality,
    extract_content_anchors,
    extract_event_markers,
    shared_content_anchors,
)


def test_event_markers_normalize_supported_languages() -> None:
    english = extract_event_markers(
        "Q2 growth reached 4.60 percent in 2026", "", "en"
    )
    french = extract_event_markers(
        "Deuxième trimestre: 4,60 pour cent", "", "fr"
    )
    russian = extract_event_markers(
        "Во втором квартале — 4,6 процента", "", "ru"
    )

    assert english.quarters == french.quarters == russian.quarters == (
        "q2",
    )
    assert english.percentages == french.percentages == (
        "4.6",
    )
    assert russian.percentages == ("4.6",)
    assert english.years == ("2026",)


def test_english_anchor_stemming_is_conservative() -> None:
    jobs = extract_content_anchors("Jobs report", "")
    jobless = extract_content_anchors("Jobless rate", "")
    unrelated = extract_content_anchors("Jo sails", "")

    assert "jobs" in jobs.values
    assert "jobless" in jobless.values
    assert unrelated.values == ("sails",)


def test_marker_values_are_typed_and_conflicts_are_per_category() -> None:
    first = EventMarkers(("q2",), ("2026",), ("4.6",))
    second = EventMarkers(("q1",), ("2026",), ("8.2",))

    comparison = compare_event_markers(first, second)

    assert first.values == (
        "percentage:4.6",
        "quarter:q2",
        "year:2026",
    )
    assert comparison.shared == ("year:2026",)
    assert comparison.conflicting_categories == (
        MarkerCategory.QUARTER,
        MarkerCategory.PERCENTAGE,
    )


def test_short_content_quality_uses_title_and_summary_anchors() -> None:
    quality = evaluate_short_content_quality(
        "Central bank cuts interest rate", ""
    )
    generic = evaluate_short_content_quality("Live update", "")

    assert quality.informative
    assert quality.anchor_count >= 2
    assert not generic.informative


def test_jobs_and_jobless_share_an_anchor() -> None:
    jobs = Article(title="Jobs report", summary="")
    jobless = Article(title="Jobless rate", summary="")

    assert shared_content_anchors(jobs, jobless) == ("jobless",)
