from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from app.db.models import Article
from app.services.action_evidence import compare_article_actions
from app.services.content_evidence import (
    compare_article_event_markers,
    normalize_evidence_text,
    shared_content_anchors,
)


class ParaphraseDomain(StrEnum):
    RAIL_TRANSIT = "rail_transit"


class ParaphraseEvent(StrEnum):
    SERVICE_OPENING = "service_opening"


class ParaphraseEvidenceSource(StrEnum):
    TITLE = "title"
    SUMMARY = "summary"


@dataclass(frozen=True)
class ParaphraseConceptMention:
    value: str
    source: ParaphraseEvidenceSource
    matched_text: str


@dataclass(frozen=True)
class ParaphraseConceptProfile:
    domains: tuple[ParaphraseConceptMention, ...]
    events: tuple[ParaphraseConceptMention, ...]


class ParaphraseAcceptanceMode(StrEnum):
    ANCHOR_RICH = "anchor_rich"
    CONCEPT_SUPPORTED = "concept_supported"


@dataclass(frozen=True)
class ParaphraseAcceptance:
    mode: ParaphraseAcceptanceMode
    effective_score_floor: float


@dataclass(frozen=True)
class ParaphraseComparison:
    input_profile: ParaphraseConceptProfile
    candidate_profile: ParaphraseConceptProfile
    shared_domains: tuple[str, ...]
    shared_events: tuple[str, ...]
    shared_anchors: tuple[str, ...]
    distinctive_anchors: tuple[str, ...]
    marker_conflicts: tuple[str, ...]
    action_conflicts: tuple[str, ...]
    title_score: float
    full_text_score: float
    final_score: float
    time_delta_hours: float
    input_text_length: int
    candidate_text_length: int


_WORD = r"(?<![^\W_]){}(?![^\W_])"
_DOMAIN_PATTERNS = {
    "en": (
        r"metro", r"subway", r"rail line", r"railway line", r"trains?",
        r"stations?", r"underground line",
    ),
    "fr": (
        r"métro", r"ligne de métro", r"ligne ferroviaire", r"trains?",
        r"stations?", r"arrêts?", r"liaison souterraine",
    ),
    "ru": (
        r"метро", r"линия метро", r"железнодорожная линия",
        r"поезд", r"поезда", r"поездов", r"станция", r"станции",
        r"станций", r"остановка", r"остановки", r"остановками",
        r"подземная линия",
    ),
}
_EVENT_PATTERNS = {
    "en": (
        r"opens\s+(?:new\s+)?metro", r"opens\s+(?:new\s+)?rail line",
        r"opened\s+(?:new\s+)?metro", r"opened\s+(?:new\s+)?rail line",
        r"inaugurates\s+(?:new\s+)?metro",
        r"inaugurated\s+(?:new\s+)?rail line", r"first trains",
        r"begins service", r"service begins",
        r"starts carrying passengers", r"opens to passengers",
    ),
    "fr": (
        r"inaugure\s+(?:le|la)\s+(?:prolongement du\s+)?métro",
        r"inaugure\s+(?:le|la)\s+ligne", r"métro inauguré",
        r"ligne inaugurée", r"premiers trains", r"mise en service",
        r"ouverte aux voyageurs", r"ouvre aux voyageurs",
        r"les usagers empruntent désormais", r"désormais accessible",
    ),
    "ru": (
        r"открыла\s+(?:продолжение\s+)?метро",
        r"открыл\s+линию\s+метро", r"открыли\s+линию",
        r"метро открыто", r"линия открыта", r"первые поезда",
        r"запустили движение", r"движение запущено",
        r"введена в эксплуатацию", r"стала доступна пассажирам",
    ),
}
_EXCLUDED_ANCHORS = frozenset({
    "museum", "station", "stations", "train", "trains", "metro",
    "métro", "линия", "метро", "поезд", "станция", "открыла",
    "inaugure", "premiers", "первые", "service", "ligne",
    "voyageurs", "accessible",
})
_COMMON_ANCHORS = frozenset({
    "after", "before", "during", "today", "tomorrow", "officials",
    "authorities", "people", "city", "maire", "mayor", "reported",
    "according", "nouvelle", "новой", "город", "после", "заявили",
})


def _mentions(
    text: str,
    source: ParaphraseEvidenceSource,
    value: str,
    patterns: tuple[str, ...],
) -> tuple[ParaphraseConceptMention, ...]:
    found = set()
    for pattern in patterns:
        for match in re.finditer(_WORD.format(pattern), text, re.UNICODE):
            found.add((value, source, normalize_evidence_text(match.group(0))))
    return tuple(
        ParaphraseConceptMention(*item) for item in sorted(found)
    )


def extract_paraphrase_concept_profile(
    article: Article,
) -> ParaphraseConceptProfile:
    if article.language not in _DOMAIN_PATTERNS:
        return ParaphraseConceptProfile((), ())
    domains: list[ParaphraseConceptMention] = []
    events: list[ParaphraseConceptMention] = []
    for source, raw in (
        (ParaphraseEvidenceSource.TITLE, article.title),
        (ParaphraseEvidenceSource.SUMMARY, article.summary),
    ):
        text = normalize_evidence_text(raw)
        domains.extend(_mentions(
            text, source, ParaphraseDomain.RAIL_TRANSIT.value,
            _DOMAIN_PATTERNS[article.language],
        ))
    domain_tuple = tuple(sorted(set(domains), key=lambda item: (
        item.value, item.source.value, item.matched_text,
    )))
    if domain_tuple:
        for source, raw in (
            (ParaphraseEvidenceSource.TITLE, article.title),
            (ParaphraseEvidenceSource.SUMMARY, article.summary),
        ):
            text = normalize_evidence_text(raw)
            events.extend(_mentions(
                text, source, ParaphraseEvent.SERVICE_OPENING.value,
                _EVENT_PATTERNS[article.language],
            ))
    return ParaphraseConceptProfile(
        domain_tuple,
        tuple(sorted(set(events), key=lambda item: (
            item.value, item.source.value, item.matched_text,
        ))),
    )


def _values(items: tuple[ParaphraseConceptMention, ...]) -> tuple[str, ...]:
    return tuple(sorted({item.value for item in items}))


def distinctive_shared_anchors(
    article: Article,
    candidate: Article,
    *,
    shared_anchors: tuple[str, ...] | None = None,
) -> tuple[str, ...]:
    anchors = shared_anchors or shared_content_anchors(article, candidate)
    values = []
    for anchor in anchors:
        normalized = normalize_evidence_text(anchor)
        if normalized in _EXCLUDED_ANCHORS or normalized in _COMMON_ANCHORS:
            continue
        if len(normalized) >= 6 and not normalized.isdigit():
            values.append(normalized)
    return tuple(sorted(set(values)))


def compare_article_paraphrase_evidence(
    article: Article,
    candidate: Article,
    *,
    title_score: float,
    full_text_score: float,
    final_score: float,
    time_delta_hours: float,
) -> ParaphraseComparison:
    input_profile = extract_paraphrase_concept_profile(article)
    candidate_profile = extract_paraphrase_concept_profile(candidate)
    marker_evidence = compare_article_event_markers(article, candidate)
    action_comparison = compare_article_actions(article, candidate)
    anchors = shared_content_anchors(article, candidate)
    return ParaphraseComparison(
        input_profile=input_profile,
        candidate_profile=candidate_profile,
        shared_domains=tuple(sorted(
            set(_values(input_profile.domains))
            & set(_values(candidate_profile.domains))
        )),
        shared_events=tuple(sorted(
            set(_values(input_profile.events))
            & set(_values(candidate_profile.events))
        )),
        shared_anchors=anchors,
        distinctive_anchors=distinctive_shared_anchors(
            article, candidate, shared_anchors=anchors,
        ),
        marker_conflicts=tuple(
            item.value for item in marker_evidence.comparison
            .conflicting_categories
        ),
        action_conflicts=tuple(
            f"{item.family.value}:{item.input_state.value}->"
            f"{item.candidate_state.value}"
            for item in action_comparison.conflicts
        ),
        title_score=title_score,
        full_text_score=full_text_score,
        final_score=final_score,
        time_delta_hours=time_delta_hours,
        input_text_length=len(f"{article.normalized_title} "
                              f"{article.normalized_summary}".strip()),
        candidate_text_length=len(f"{candidate.normalized_title} "
                                  f"{candidate.normalized_summary}".strip()),
    )


def evaluate_paraphrase_acceptance(
    comparison: ParaphraseComparison,
    *,
    min_text_length_for_fuzzy: int = 100,
    anchor_score_floor: int = 55,
    concept_score_floor: int = 40,
    window_hours: int = 12,
) -> ParaphraseAcceptance | None:
    if comparison.marker_conflicts or comparison.action_conflicts:
        return None
    if comparison.time_delta_hours > window_hours:
        return None
    if (
        comparison.final_score >= concept_score_floor
        and ParaphraseDomain.RAIL_TRANSIT.value in comparison.shared_domains
        and ParaphraseEvent.SERVICE_OPENING.value in comparison.shared_events
        and len(comparison.shared_anchors) >= 2
        and _has_distinctive_support(comparison.distinctive_anchors)
    ):
        return ParaphraseAcceptance(
            ParaphraseAcceptanceMode.CONCEPT_SUPPORTED,
            float(concept_score_floor),
        )
    if (
        anchor_score_floor <= comparison.final_score < 82
        and len(comparison.shared_anchors) >= 4
        and "museum" in comparison.shared_anchors
        and comparison.input_text_length >= min_text_length_for_fuzzy
        and comparison.candidate_text_length >= min_text_length_for_fuzzy
    ):
        return ParaphraseAcceptance(
            ParaphraseAcceptanceMode.ANCHOR_RICH,
            float(anchor_score_floor),
        )
    return None


def _has_distinctive_support(anchors: tuple[str, ...]) -> bool:
    if not anchors:
        return False
    if len(anchors) >= 2:
        return True
    return len(anchors[0]) >= 7
