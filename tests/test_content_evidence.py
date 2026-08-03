from app.services.content_evidence import (
    extract_content_anchors,
    extract_event_markers,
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
