from app.db.models import Article
from app.services.deduplicator import (
    article_text,
    reusable_url_content_evidence,
)


def make_article(title: str, summary: str = "") -> Article:
    return Article(
        source_id=1,
        feed_id=1,
        external_id=title,
        title=title,
        summary=summary,
        canonical_url="https://example.test/live",
        language="en",
        normalized_title=title.lower(),
        normalized_summary=summary.lower(),
        text_hash=title,
        raw_payload_json="{}",
    )


def test_article_text_combines_normalized_title_and_summary() -> None:
    article = Article(
        source_id=1,
        feed_id=1,
        external_id="1",
        title="Title",
        summary="Summary",
        canonical_url="https://example.test/a",
        language="en",
        normalized_title="title",
        normalized_summary="summary",
        text_hash="abc",
        raw_payload_json="{}",
    )
    assert article_text(article) == "title summary"


def test_reusable_url_evidence_finds_english_event_anchors() -> None:
    first = make_article(
        "Live: Harborview referendum count begins",
        "Officials count ballots on the waterfront redevelopment plan.",
    )
    second = make_article(
        "Harborview voters reject waterfront plan",
        "The final referendum tally showed a majority.",
    )

    evidence = reusable_url_content_evidence(first, second)

    assert evidence.shared_anchor_count >= 2
    assert tuple(sorted(evidence.shared_anchors)) == evidence.shared_anchors


def test_reusable_url_evidence_rejects_shared_location_only() -> None:
    vote = make_article("Harborview voters reject waterfront plan")
    fire = make_article("Live: Fire closes Harborview market")

    evidence = reusable_url_content_evidence(vote, fire)

    assert evidence.shared_anchor_count == 1


def test_reusable_url_evidence_preserves_hyphenated_anchor() -> None:
    vote = make_article(
        "Dépouillement à Port-Rivage",
        "Les bulletins concernent le projet.",
    )
    result = make_article(
        "Les électeurs de Port-Rivage rejettent le projet"
    )
    fire = make_article(
        "Direct : un incendie ferme le marché de Port-Rivage"
    )

    same_event = reusable_url_content_evidence(vote, result)
    different_event = reusable_url_content_evidence(result, fire)

    assert "port-rivage" in same_event.shared_anchors
    assert "projet" in same_event.shared_anchors
    assert different_event.shared_anchors == ("port-rivage",)


def test_reusable_url_evidence_matches_russian_inflections() -> None:
    first = make_article("Прямой эфир: выборы в Горинске")
    second = make_article("Результаты выборов из Горинска")
    storm = make_article("Шторм достиг Горинска")

    same_event = reusable_url_content_evidence(first, second)
    different_event = reusable_url_content_evidence(second, storm)

    assert same_event.shared_anchor_count >= 2
    assert different_event.shared_anchor_count == 1
