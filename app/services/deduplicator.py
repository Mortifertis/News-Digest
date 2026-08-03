from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Literal

from rapidfuzz import fuzz
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.db.models import Article, ClusterArticle, StoryCluster
from app.services.content_evidence import (
    EventMarkers,
    extract_content_anchors,
    extract_event_markers,
    normalize_evidence_text,
    shared_content_anchors,
)
from app.services.settings_service import get_int_setting
from app.services.url_policy import is_reusable_canonical_url


@dataclass(frozen=True)
class ArticlePairScore:
    title_score: float
    full_text_score: float

    @property
    def final_score(self) -> float:
        return max(self.title_score, self.full_text_score)


@dataclass(frozen=True)
class ExactCandidate:
    cluster: StoryCluster
    article: Article
    match_type: Literal["exact_url", "reusable_url", "exact_hash"]
    time_delta_hours: float


class ReusableUrlGuardOutcome(StrEnum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"


@dataclass(frozen=True)
class ReusableUrlGuardDecision:
    candidate: ExactCandidate
    score: ArticlePairScore
    shared_anchors: tuple[str, ...]
    shared_anchor_count: int
    threshold: int
    outcome: ReusableUrlGuardOutcome


@dataclass(frozen=True)
class ExactSearchResult:
    candidate: ExactCandidate | None
    reusable_url_guard: ReusableUrlGuardDecision | None


@dataclass(frozen=True)
class FuzzyCandidate:
    cluster: StoryCluster
    article: Article
    score: ArticlePairScore

    @property
    def title_score(self) -> float:
        return self.score.title_score

    @property
    def full_text_score(self) -> float:
        return self.score.full_text_score

    @property
    def final_score(self) -> float:
        return self.score.final_score


class FuzzySearchReason(StrEnum):
    SHORT_INPUT_TEXT = "short_input_text"
    NO_CANDIDATE_IN_WINDOW = "no_candidate_in_window"
    ALL_CANDIDATES_TOO_SHORT = "all_candidates_too_short"


@dataclass(frozen=True)
class FuzzySearchResult:
    candidate: FuzzyCandidate | None
    absence_reason: FuzzySearchReason | None


@dataclass(frozen=True)
class ShortTextEvidence:
    title_score: float
    shared_anchors: tuple[str, ...]
    shared_markers: tuple[str, ...]


@dataclass(frozen=True)
class ShortTextCandidate:
    cluster: StoryCluster
    article: Article
    evidence: ShortTextEvidence
    time_delta_hours: float


class ShortTextSearchReason(StrEnum):
    TITLE_TOO_SHORT = "short_title_too_short"
    INSUFFICIENT_EVIDENCE = "short_text_insufficient_evidence"
    NO_CANDIDATE_IN_WINDOW = "short_text_no_candidate_in_window"


@dataclass(frozen=True)
class ShortTextSearchResult:
    candidate: ShortTextCandidate | None
    absence_reason: ShortTextSearchReason | None


def article_text(article: Article) -> str:
    return f"{article.normalized_title} {article.normalized_summary}".strip()


def article_event_time(article: Article) -> datetime:
    """Return the time at which an article's reported event occurred."""
    return article.published_at or article.created_at or datetime.now(UTC)


def article_event_time_expression() -> ColumnElement[datetime]:
    """Build the database expression equivalent of ``article_event_time``."""
    return func.coalesce(Article.published_at, Article.created_at)


def score_article_pair(
    article: Article, candidate: Article
) -> ArticlePairScore:
    return ArticlePairScore(
        title_score=float(
            fuzz.token_set_ratio(
                article.normalized_title,
                candidate.normalized_title,
            )
        ),
        full_text_score=float(
            fuzz.token_set_ratio(
                article_text(article), article_text(candidate)
            )
        ),
    )


@dataclass(frozen=True)
class ReusableUrlContentEvidence:
    shared_anchors: tuple[str, ...]
    shared_anchor_count: int
    pair_score: ArticlePairScore


def reusable_url_content_evidence(
    article: Article,
    candidate: Article,
) -> ReusableUrlContentEvidence:
    """Return deterministic content and anchor evidence for a rolling URL."""
    shared = shared_content_anchors(article, candidate)
    return ReusableUrlContentEvidence(
        shared_anchors=shared,
        shared_anchor_count=len(shared),
        pair_score=score_article_pair(article, candidate),
    )


def _exact_duplicate_query(
    session: Session,
    article: Article,
    *,
    field: ColumnElement[str],
    value: str,
    window_setting: str,
    default_window: int,
):
    event_time = article_event_time(article)
    window = timedelta(
        hours=get_int_setting(session, window_setting, default_window)
    )
    candidate_time = article_event_time_expression()
    return (
        select(Article)
        .join(ClusterArticle, ClusterArticle.article_id == Article.id)
        .where(Article.id != article.id)
        .where(Article.language == article.language)
        .where(field == value)
        .where(candidate_time >= event_time - window)
        .where(candidate_time <= event_time + window)
        .order_by(candidate_time.desc(), Article.id)
        .limit(1)
    )


def find_exact_match(
    session: Session, article: Article
) -> ExactCandidate | None:
    return find_exact_match_diagnostics(session, article).candidate


def find_exact_match_diagnostics(
    session: Session, article: Article
) -> ExactSearchResult:
    guard = None
    row = session.execute(
        _exact_duplicate_query(
            session,
            article,
            field=Article.canonical_url,
            value=article.canonical_url,
            window_setting="exact_url_window_hours",
            default_window=720,
        )
        .join(StoryCluster, StoryCluster.id == ClusterArticle.cluster_id)
        .with_only_columns(Article, StoryCluster)
    ).first()
    if row is not None:
        candidate, cluster = row
        exact_candidate = ExactCandidate(
            cluster=cluster,
            article=candidate,
            match_type="exact_url",
            time_delta_hours=_time_delta_hours(article, candidate),
        )
        if not is_reusable_canonical_url(article.canonical_url):
            return ExactSearchResult(exact_candidate, None)
        reusable_candidate = ExactCandidate(
            cluster=cluster,
            article=candidate,
            match_type="reusable_url",
            time_delta_hours=exact_candidate.time_delta_hours,
        )
        evidence = reusable_url_content_evidence(article, candidate)
        score = evidence.pair_score
        threshold = get_int_setting(
            session, "reusable_url_similarity_threshold", 40
        )
        outcome = (
            ReusableUrlGuardOutcome.ACCEPTED
            if evidence.shared_anchor_count >= 2
            and score.final_score >= threshold
            else ReusableUrlGuardOutcome.REJECTED
        )
        guard = ReusableUrlGuardDecision(
            reusable_candidate,
            score,
            evidence.shared_anchors,
            evidence.shared_anchor_count,
            threshold,
            outcome,
        )
        if outcome is ReusableUrlGuardOutcome.ACCEPTED:
            return ExactSearchResult(reusable_candidate, guard)

    row = session.execute(
        _exact_duplicate_query(
            session,
            article,
            field=Article.text_hash,
            value=article.text_hash,
            window_setting="exact_hash_window_hours",
            default_window=72,
        )
        .join(StoryCluster, StoryCluster.id == ClusterArticle.cluster_id)
        .with_only_columns(Article, StoryCluster)
    ).first()
    if row is None:
        return ExactSearchResult(None, guard)
    candidate, cluster = row
    return ExactSearchResult(
        ExactCandidate(
            cluster=cluster,
            article=candidate,
            match_type="exact_hash",
            time_delta_hours=_time_delta_hours(article, candidate),
        ),
        guard,
    )


def _shared_markers(
    first: EventMarkers,
    second: EventMarkers,
) -> tuple[str, ...]:
    for left, right in (
        (first.quarters, second.quarters),
        (first.years, second.years),
        (first.percentages, second.percentages),
    ):
        if left and right and not set(left) & set(right):
            return ()
    return tuple(sorted(set(first.values) & set(second.values)))


def find_short_text_candidate_diagnostics(
    session: Session,
    article: Article,
) -> ShortTextSearchResult:
    title = normalize_evidence_text(article.title).strip()
    if len(title) < 20:
        return ShortTextSearchResult(
            None, ShortTextSearchReason.TITLE_TOO_SHORT
        )
    if extract_content_anchors(article.title, article.summary).count < 2:
        return ShortTextSearchResult(
            None, ShortTextSearchReason.INSUFFICIENT_EVIDENCE
        )
    window = get_int_setting(
        session, "short_text_candidate_window_hours", 24
    )
    event_time = article_event_time(article)
    since = event_time - timedelta(hours=window)
    until = event_time + timedelta(hours=window)
    clusters = _candidate_clusters(session, article, since, until)
    if not clusters:
        return ShortTextSearchResult(
            None, ShortTextSearchReason.NO_CANDIDATE_IN_WINDOW
        )
    threshold = get_int_setting(
        session, "short_text_title_similarity_threshold", 95
    )
    markers = extract_event_markers(
        article.title, article.summary, article.language
    )
    accepted: list[ShortTextCandidate] = []
    for cluster in clusters:
        for candidate in _cluster_articles(
            session, cluster, article, since, until
        ):
            if len(normalize_evidence_text(candidate.title).strip()) < 20:
                continue
            anchors = shared_content_anchors(article, candidate)
            candidate_markers = extract_event_markers(
                candidate.title, candidate.summary, candidate.language
            )
            shared_markers = _shared_markers(markers, candidate_markers)
            score = float(fuzz.token_set_ratio(title, candidate.title))
            time_delta = _time_delta_hours(article, candidate)
            high_title = (
                score >= threshold and len(anchors) >= 2
                and time_delta > 0
            )
            marker_supported = (
                score >= 20 and len(anchors) >= 1
                and len(shared_markers) >= 1
            )
            if high_title or marker_supported:
                accepted.append(ShortTextCandidate(
                    cluster, candidate,
                    ShortTextEvidence(score, anchors, shared_markers),
                    time_delta,
                ))
    if not accepted:
        return ShortTextSearchResult(
            None, ShortTextSearchReason.INSUFFICIENT_EVIDENCE
        )
    accepted.sort(key=lambda item: (
        -len(item.evidence.shared_markers),
        -len(item.evidence.shared_anchors),
        -item.evidence.title_score,
        item.time_delta_hours,
        -article_event_time(item.article).timestamp(),
        item.article.id,
    ))
    return ShortTextSearchResult(accepted[0], None)


def _time_delta_hours(article: Article, candidate: Article) -> float:
    delta = article_event_time(article) - article_event_time(candidate)
    return abs(delta.total_seconds() / 3600)


def _candidate_clusters(
    session: Session,
    article: Article,
    since: datetime,
    until: datetime,
) -> list[StoryCluster]:
    return list(
        session.scalars(
            select(StoryCluster)
            .join(ClusterArticle)
            .join(Article, Article.id == ClusterArticle.article_id)
            .where(Article.id != article.id)
            .where(Article.language == article.language)
            .where(article_event_time_expression() >= since)
            .where(article_event_time_expression() <= until)
            .order_by(StoryCluster.id)
            .distinct()
        )
    )


def _cluster_articles(
    session: Session,
    cluster: StoryCluster,
    article: Article,
    since: datetime,
    until: datetime,
) -> list[Article]:
    return list(
        session.scalars(
            select(Article)
            .join(ClusterArticle, ClusterArticle.article_id == Article.id)
            .where(ClusterArticle.cluster_id == cluster.id)
            .where(Article.id != article.id)
            .where(Article.language == article.language)
            .where(article_event_time_expression() >= since)
            .where(article_event_time_expression() <= until)
            .order_by(Article.id)
        )
    )


def find_best_fuzzy_candidate(
    session: Session, article: Article
) -> FuzzyCandidate | None:
    return find_fuzzy_candidate_diagnostics(session, article).candidate


def find_fuzzy_candidate_diagnostics(
    session: Session, article: Article
) -> FuzzySearchResult:
    window_hours = get_int_setting(session, "fuzzy_candidate_window_hours", 72)
    event_time = article_event_time(article)
    since = event_time - timedelta(hours=window_hours)
    until = event_time + timedelta(hours=window_hours)
    best_candidate = None
    new_text = article_text(article)
    min_length = get_int_setting(session, "min_text_length_for_fuzzy", 100)
    if len(new_text) < min_length:
        return FuzzySearchResult(None, FuzzySearchReason.SHORT_INPUT_TEXT)

    clusters = _candidate_clusters(session, article, since, until)
    if not clusters:
        return FuzzySearchResult(
            None, FuzzySearchReason.NO_CANDIDATE_IN_WINDOW
        )
    saw_article = False
    for cluster in clusters:
        candidates = _cluster_articles(
            session, cluster, article, since, until
        )
        for candidate in candidates:
            saw_article = True
            candidate_text = article_text(candidate)
            if len(candidate_text) < min_length:
                continue
            current = FuzzyCandidate(
                cluster=cluster,
                article=candidate,
                score=score_article_pair(article, candidate),
            )
            if (
                best_candidate is None
                or current.final_score > best_candidate.final_score
            ):
                best_candidate = current
    if best_candidate is None:
        reason = (
            FuzzySearchReason.ALL_CANDIDATES_TOO_SHORT
            if saw_article
            else FuzzySearchReason.NO_CANDIDATE_IN_WINDOW
        )
        return FuzzySearchResult(None, reason)
    return FuzzySearchResult(best_candidate, None)


def fuzzy_threshold(session: Session, article: Article) -> int:
    return get_int_setting(
        session,
        f"fuzzy_threshold_{article.language}",
        get_int_setting(session, "fuzzy_threshold_default", 82),
    )


def decide_fuzzy_match(
    candidate: FuzzyCandidate | None, threshold: int
) -> tuple[StoryCluster, float] | None:
    if candidate is None or candidate.final_score < threshold:
        return None
    return candidate.cluster, candidate.final_score


def find_fuzzy_cluster(
    session: Session, article: Article
) -> tuple[StoryCluster, float] | None:
    candidate = find_best_fuzzy_candidate(session, article)
    return decide_fuzzy_match(candidate, fuzzy_threshold(session, article))
