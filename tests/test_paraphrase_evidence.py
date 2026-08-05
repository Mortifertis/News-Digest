from datetime import UTC, datetime

from app.db.models import Article
from app.services.normalizer import normalize_article_fields
from app.services.paraphrase_evidence import (
    ParaphraseDomain,
    ParaphraseEvent,
    extract_paraphrase_concept_profile,
)


def article(title: str, summary: str = "", language: str = "en") -> Article:
    fields = normalize_article_fields(
        title, summary, f"https://example.invalid/{hash(title)}"
    )
    return Article(
        source_id=1,
        feed_id=1,
        title=fields["title"],
        summary=fields["summary"],
        canonical_url=fields["canonical_url"],
        normalized_title=fields["normalized_title"],
        normalized_summary=fields["normalized_summary"],
        text_hash=fields["text_hash"],
        published_at=datetime(2026, 1, 1, tzinfo=UTC),
        language=language,
        raw_payload_json="{}",
    )


def values(items):
    return {item.value for item in items}


def test_extracts_multilingual_rail_service_opening_concepts() -> None:
    samples = (
        article("City opens new metro extension", language="en"),
        article(
            "First trains begin service on the new subway line",
            language="en",
        ),
        article(
            "La maire inaugure le prolongement du métro de Rivenord",
            language="fr",
        ),
        article(
            "Premiers trains sur la nouvelle ligne de Rivenord",
            language="fr",
        ),
        article("Мэр открыла продолжение метро", language="ru"),
        article(
            "Первые поезда пошли по новой линии метро",
            language="ru",
        ),
    )
    for sample in samples:
        profile = extract_paraphrase_concept_profile(sample)
        assert values(profile.domains) == {ParaphraseDomain.RAIL_TRANSIT}
        assert values(profile.events) == {ParaphraseEvent.SERVICE_OPENING}
        assert profile == extract_paraphrase_concept_profile(sample)


def test_avoids_generic_opening_and_line_false_positives() -> None:
    false_events = (
        article("President opens parliament"),
        article("Police open investigation"),
        article("New shop opens downtown"),
        article("Компания открыла офис", language="ru"),
        article("Следователи открыли дело", language="ru"),
        article("Le ministre ouvre la réunion", language="fr"),
    )
    for sample in false_events:
        assert extract_paraphrase_concept_profile(sample).events == ()

    false_domains = (
        article("line of argument"),
        article("product line"),
        article("phone line"),
        article("очередная линия текста", language="ru"),
        article("ligne de produits", language="fr"),
    )
    for sample in false_domains:
        assert extract_paraphrase_concept_profile(sample).domains == ()
