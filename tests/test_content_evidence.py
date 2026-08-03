import pytest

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
    first = EventMarkers(
        quarters=("q2",), years=("2026",), percentages=("4.6",)
    )
    second = EventMarkers(
        quarters=("q1",), years=("2026",), percentages=("8.2",)
    )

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


@pytest.mark.parametrize(
    ("language", "value", "expected"),
    [
        ("en", "2026-03-15", "2026-03-15"),
        ("en", "15.03.2026", "2026-03-15"),
        ("en", "March 15, 2026", "2026-03-15"),
        ("en", "15 March 2026", "2026-03-15"),
        ("fr", "15 mars 2026", "2026-03-15"),
        ("ru", "15 марта 2026", "2026-03-15"),
        ("en", "March 15", "03-15"),
        ("fr", "15 mars", "03-15"),
        ("ru", "15 марта", "03-15"),
    ],
)
def test_explicit_dates_are_normalized(
    language: str,
    value: str,
    expected: str,
) -> None:
    markers = extract_event_markers(value, "", language)

    assert markers.dates == (expected,)


@pytest.mark.parametrize(
    "value",
    ["31.02.2026", "03/04/2026", "today", "hier", "завтра"],
)
def test_invalid_ambiguous_and_relative_dates_are_ignored(value: str) -> None:
    assert extract_event_markers(value, "", "en").dates == ()


def test_generic_numbers_are_normalized_and_category_components_excluded(
) -> None:
    markers = extract_event_markers(
        "Q2 report: 7,0 cases, 4.5% on 2026-03-15 in 2025",
        "",
        "en",
    )

    assert markers.numbers == ("7",)
    assert "number:7" in markers.values
    assert markers.values == tuple(sorted(markers.values))
