from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Literal

from rapidfuzz import fuzz
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.db.models import Article, ClusterArticle, StoryCluster
from app.services.action_evidence import (
    ActionComparison,
    compare_article_actions,
)
from app.services.content_evidence import (
    ArticleMarkerEvidence,
    compare_article_event_markers,
    evaluate_short_content_quality,
    normalize_evidence_text,
    shared_content_anchors,
)
from app.services.paraphrase_evidence import (
    ParaphraseAcceptance,
    ParaphraseComparison,
    compare_article_paraphrase_evidence,
    evaluate_paraphrase_acceptance,
)
from app.services.settings_service import get_int_setting
from app.services.url_policy import is_reusable_canonical_url

SHORT_TEXT_MARKER_SCORE_FLOOR = 20


class ShortTextAcceptanceMode(StrEnum):
    HIGH_TITLE = "high_title"
    MARKER_SUPPORTED = "marker_supported"


class ShortTextRejectionReason(StrEnum):
    CANDIDATE_TITLE_TOO_SHORT = "candidate_title_too_short"
    INSUFFICIENT_SHARED_ANCHORS = "insufficient_shared_anchors"
    NO_SHARED_MARKER = "no_shared_marker"
    MARKER_CONFLICT = "marker_conflict"
    ACTION_CONFLICT = "action_conflict"
    HIGH_TITLE_BELOW_THRESHOLD = "high_title_below_threshold"
    MARKER_SCORE_BELOW_FLOOR = "marker_score_below_floor"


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


class ReusableUrlRejectionReason(StrEnum):
    INSUFFICIENT_ANCHORS = "insufficient_anchors"
    BELOW_THRESHOLD = "below_threshold"
    MARKER_CONFLICT = "marker_conflict"
    ACTION_CONFLICT = "action_conflict"


@dataclass(frozen=True)
class ReusableUrlGuardDecision:
    candidate: ExactCandidate
    score: ArticlePairScore
    shared_anchors: tuple[str, ...]
    shared_anchor_count: int
    threshold: int
    outcome: ReusableUrlGuardOutcome
    marker_evidence: ArticleMarkerEvidence
    action_comparison: ActionComparison
    rejection_reasons: tuple[str, ...]


@dataclass(frozen=True)
class ExactSearchResult:
    candidate: ExactCandidate | None
    reusable_url_guard: ReusableUrlGuardDecision | None


@dataclass(frozen=True)
class FuzzyCandidate:
    cluster: StoryCluster
    article: Article
    score: ArticlePairScore
    marker_evidence: ArticleMarkerEvidence
    action_comparison: ActionComparison
    time_delta_hours: float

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
    ALL_CANDIDATES_MARKER_CONFLICT = "all_candidates_marker_conflict"
    ALL_CANDIDATES_ACTION_CONFLICT = "all_candidates_action_conflict"
    ALL_CANDIDATES_EVIDENCE_CONFLICT = "all_candidates_evidence_conflict"


class FuzzyRejectionReason(StrEnum):
    MARKER_CONFLICT = "marker_conflict"
    ACTION_CONFLICT = "action_conflict"


@dataclass(frozen=True)
class FuzzyCandidateEvaluation:
    cluster: StoryCluster
    article: Article
    score: ArticlePairScore
    marker_evidence: ArticleMarkerEvidence
    action_comparison: ActionComparison
    time_delta_hours: float
    rejection_reasons: tuple[str, ...]


@dataclass(frozen=True)
class FuzzySearchResult:
    candidate: FuzzyCandidate | None
    best_rejected: FuzzyCandidateEvaluation | None
    absence_reason: FuzzySearchReason | None




@dataclass(frozen=True)
class ParaphraseCandidate:
    cluster: StoryCluster
    article: Article
    comparison: ParaphraseComparison
    acceptance: ParaphraseAcceptance


@dataclass(frozen=True)
class ParaphraseCandidateEvaluation:
    cluster: StoryCluster
    article: Article
    comparison: ParaphraseComparison
    rejection_reasons: tuple[str, ...]


@dataclass(frozen=True)
class ParaphraseSearchResult:
    candidate: ParaphraseCandidate | None
    best_rejected: ParaphraseCandidateEvaluation | None
    absence_reason: str | None


@dataclass(frozen=True)
class ShortTextEvidence:
    title_score: float
    shared_anchors: tuple[str, ...]
    shared_markers: tuple[str, ...]
    conflicting_marker_categories: tuple[str, ...]
    action_comparison: ActionComparison
    acceptance_mode: ShortTextAcceptanceMode | None
    effective_threshold: float | None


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
    best_rejected: ShortTextCandidateEvaluation | None
    absence_reason: ShortTextSearchReason | None


@dataclass(frozen=True)
class ShortTextCandidateEvaluation:
    cluster: StoryCluster
    article: Article
    title_score: float
    shared_anchors: tuple[str, ...]
    shared_markers: tuple[str, ...]
    conflicting_marker_categories: tuple[str, ...]
    action_comparison: ActionComparison
    time_delta_hours: float
    high_title_passed: bool
    marker_supported_passed: bool
    acceptance_mode: ShortTextAcceptanceMode | None
    effective_threshold: float | None
    rejection_reasons: tuple[str, ...]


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
        marker_evidence = compare_article_event_markers(article, candidate)
        action_comparison = compare_article_actions(article, candidate)
        score = evidence.pair_score
        threshold = get_int_setting(
            session, "reusable_url_similarity_threshold", 40
        )
        outcome = (
            ReusableUrlGuardOutcome.ACCEPTED
            if evidence.shared_anchor_count >= 2
            and score.final_score >= threshold
            and not marker_evidence.comparison.conflicting_categories
            and not action_comparison.conflicts
            else ReusableUrlGuardOutcome.REJECTED
        )
        rejection_reasons: list[str] = []
        if evidence.shared_anchor_count < 2:
            rejection_reasons.append(
                ReusableUrlRejectionReason.INSUFFICIENT_ANCHORS
            )
        if score.final_score < threshold:
            rejection_reasons.append(ReusableUrlRejectionReason.BELOW_THRESHOLD)
        if marker_evidence.comparison.conflicting_categories:
            rejection_reasons.append(ReusableUrlRejectionReason.MARKER_CONFLICT)
        if action_comparison.conflicts:
            rejection_reasons.append(ReusableUrlRejectionReason.ACTION_CONFLICT)
        guard = ReusableUrlGuardDecision(
            reusable_candidate,
            score,
            evidence.shared_anchors,
            evidence.shared_anchor_count,
            threshold,
            outcome,
            marker_evidence,
            action_comparison,
            tuple(rejection_reasons),
        )
        if outcome is ReusableUrlGuardOutcome.ACCEPTED:
            return ExactSearchResult(reusable_candidate, guard)

    hash_rows = session.execute(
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
        .limit(None)
    ).all()
    minimum = get_int_setting(session, "min_text_length_for_fuzzy", 100)
    input_quality = evaluate_short_content_quality(
        article.title, article.summary
    )
    for candidate, cluster in hash_rows:
        if len(article_text(article)) < minimum:
            candidate_quality = evaluate_short_content_quality(
                candidate.title, candidate.summary
            )
            if (
                not input_quality.informative
                or not candidate_quality.informative
            ):
                continue
        return ExactSearchResult(
            ExactCandidate(
                cluster=cluster,
                article=candidate,
                match_type="exact_hash",
                time_delta_hours=_time_delta_hours(article, candidate),
            ),
            guard,
        )
    return ExactSearchResult(None, guard)


def find_short_text_candidate_diagnostics(
    session: Session,
    article: Article,
) -> ShortTextSearchResult:
    title = normalize_evidence_text(article.title).strip()
    quality = evaluate_short_content_quality(article.title, article.summary)
    if quality.normalized_title_length < 20:
        return ShortTextSearchResult(
            None, None, ShortTextSearchReason.TITLE_TOO_SHORT
        )
    if not quality.informative:
        return ShortTextSearchResult(
            None, None, ShortTextSearchReason.INSUFFICIENT_EVIDENCE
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
            None, None, ShortTextSearchReason.NO_CANDIDATE_IN_WINDOW
        )
    threshold = get_int_setting(
        session, "short_text_title_similarity_threshold", 95
    )
    accepted: list[ShortTextCandidate] = []
    rejected: list[ShortTextCandidateEvaluation] = []
    for cluster in clusters:
        for candidate in _cluster_articles(
            session, cluster, article, since, until
        ):
            candidate_quality = evaluate_short_content_quality(
                candidate.title, candidate.summary
            )
            anchors = shared_content_anchors(article, candidate)
            marker_evidence = compare_article_event_markers(
                article, candidate
            )
            marker_comparison = marker_evidence.comparison
            action_comparison = compare_article_actions(article, candidate)
            shared_markers = marker_comparison.shared_identity_markers
            supporting_markers = tuple(
                value for value in shared_markers
                if not value.startswith("year:")
            )
            conflicts = tuple(
                category.value
                for category in marker_comparison.conflicting_categories
            )
            candidate_title = normalize_evidence_text(
                candidate.title
            ).strip()
            score = float(fuzz.token_set_ratio(title, candidate_title))
            time_delta = _time_delta_hours(article, candidate)
            high_title = (
                score >= threshold and len(anchors) >= 2
                and not conflicts and candidate_quality.informative
                and not action_comparison.conflicts
            )
            marker_supported = (
                score >= SHORT_TEXT_MARKER_SCORE_FLOOR
                and len(anchors) >= 1
                and len(supporting_markers) >= 1
                and not conflicts
                and candidate_quality.normalized_title_length >= 20
                and not action_comparison.conflicts
            )
            mode = (
                ShortTextAcceptanceMode.HIGH_TITLE
                if high_title
                else ShortTextAcceptanceMode.MARKER_SUPPORTED
                if marker_supported
                else None
            )
            effective_threshold = (
                float(
                    threshold
                    if mode is ShortTextAcceptanceMode.HIGH_TITLE
                    else SHORT_TEXT_MARKER_SCORE_FLOOR
                )
                if mode is not None
                else None
            )
            reasons: list[str] = []
            if candidate_quality.normalized_title_length < 20:
                reasons.append(
                    ShortTextRejectionReason.CANDIDATE_TITLE_TOO_SHORT
                )
            if len(anchors) < 2:
                reasons.append(
                    ShortTextRejectionReason.INSUFFICIENT_SHARED_ANCHORS
                )
            if not shared_markers:
                reasons.append(ShortTextRejectionReason.NO_SHARED_MARKER)
            if conflicts:
                reasons.append(ShortTextRejectionReason.MARKER_CONFLICT)
            if action_comparison.conflicts:
                reasons.append(ShortTextRejectionReason.ACTION_CONFLICT)
            if score < threshold:
                reasons.append(
                    ShortTextRejectionReason.HIGH_TITLE_BELOW_THRESHOLD
                )
            if score < SHORT_TEXT_MARKER_SCORE_FLOOR:
                reasons.append(
                    ShortTextRejectionReason.MARKER_SCORE_BELOW_FLOOR
                )
            evaluation = ShortTextCandidateEvaluation(
                cluster, candidate, score, anchors, shared_markers,
                conflicts, action_comparison, time_delta, high_title,
                marker_supported,
                mode, effective_threshold, tuple(reasons),
            )
            if high_title or marker_supported:
                accepted.append(ShortTextCandidate(
                    cluster, candidate,
                    ShortTextEvidence(
                        score, anchors, shared_markers, conflicts,
                        action_comparison, mode, effective_threshold,
                    ),
                    time_delta,
                ))
            else:
                rejected.append(evaluation)
    if not accepted:
        rejected.sort(key=_short_evaluation_rank)
        return ShortTextSearchResult(
            None, rejected[0] if rejected else None,
            ShortTextSearchReason.INSUFFICIENT_EVIDENCE,
        )
    accepted.sort(key=lambda item: (
        -len(item.evidence.shared_markers),
        -len(item.evidence.shared_anchors),
        -item.evidence.title_score,
        item.time_delta_hours,
        -article_event_time(item.article).timestamp(),
        item.article.id,
    ))
    return ShortTextSearchResult(accepted[0], None, None)


def _short_evaluation_rank(
    item: ShortTextCandidateEvaluation,
) -> tuple[float | int | str, ...]:
    return (
        len(item.action_comparison.conflicts),
        len(item.conflicting_marker_categories),
        -len(item.shared_markers),
        -len(item.shared_anchors),
        -item.title_score,
        item.time_delta_hours,
        -article_event_time(item.article).timestamp(),
        item.article.id,
    )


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
        return FuzzySearchResult(
            None, None, FuzzySearchReason.SHORT_INPUT_TEXT
        )

    clusters = _candidate_clusters(session, article, since, until)
    if not clusters:
        return FuzzySearchResult(
            None, None, FuzzySearchReason.NO_CANDIDATE_IN_WINDOW
        )
    saw_article = False
    compatible: list[FuzzyCandidate] = []
    rejected: list[FuzzyCandidateEvaluation] = []
    for cluster in clusters:
        candidates = _cluster_articles(
            session, cluster, article, since, until
        )
        for candidate in candidates:
            saw_article = True
            candidate_text = article_text(candidate)
            if len(candidate_text) < min_length:
                continue
            score = score_article_pair(article, candidate)
            marker_evidence = compare_article_event_markers(
                article, candidate
            )
            action_comparison = compare_article_actions(article, candidate)
            time_delta = _time_delta_hours(article, candidate)
            marker_conflict = bool(
                marker_evidence.comparison.conflicting_categories
            )
            action_conflict = bool(action_comparison.conflicts)
            if marker_conflict or action_conflict:
                reasons = (
                    *((FuzzyRejectionReason.MARKER_CONFLICT,)
                      if marker_conflict else ()),
                    *((FuzzyRejectionReason.ACTION_CONFLICT,)
                      if action_conflict else ()),
                )
                rejected.append(
                    FuzzyCandidateEvaluation(
                        cluster,
                        candidate,
                        score,
                        marker_evidence,
                        action_comparison,
                        time_delta,
                        reasons,
                    )
                )
                continue
            current = FuzzyCandidate(
                cluster=cluster,
                article=candidate,
                score=score,
                marker_evidence=marker_evidence,
                action_comparison=action_comparison,
                time_delta_hours=time_delta,
            )
            compatible.append(current)
    compatible.sort(key=lambda item: (
        -item.final_score, -item.title_score, -item.full_text_score,
        item.time_delta_hours,
        -article_event_time(item.article).timestamp(), item.article.id,
    ))
    best_candidate = compatible[0] if compatible else None
    rejected.sort(key=lambda item: (
        len(item.action_comparison.conflicts),
        len(item.marker_evidence.comparison.conflicting_categories),
        -len(item.marker_evidence.comparison.shared_identity_markers),
        -item.score.final_score, -item.score.title_score,
        item.time_delta_hours,
        -article_event_time(item.article).timestamp(), item.article.id,
    ))
    if best_candidate is None:
        reason = (
            FuzzySearchReason.ALL_CANDIDATES_TOO_SHORT
            if saw_article
            else FuzzySearchReason.NO_CANDIDATE_IN_WINDOW
        )
        if rejected:
            kinds = {reason for item in rejected
                     for reason in item.rejection_reasons}
            if kinds == {FuzzyRejectionReason.MARKER_CONFLICT}:
                conflict_reason = (
                    FuzzySearchReason.ALL_CANDIDATES_MARKER_CONFLICT
                )
            elif kinds == {FuzzyRejectionReason.ACTION_CONFLICT}:
                conflict_reason = (
                    FuzzySearchReason.ALL_CANDIDATES_ACTION_CONFLICT
                )
            else:
                conflict_reason = (
                    FuzzySearchReason.ALL_CANDIDATES_EVIDENCE_CONFLICT
                )
            return FuzzySearchResult(
                None, rejected[0],
                conflict_reason,
            )
        return FuzzySearchResult(None, None, reason)
    return FuzzySearchResult(
        best_candidate, rejected[0] if rejected else None, None
    )



def _paraphrase_rejection_reasons(
    comparison: ParaphraseComparison,
    *,
    min_text_length_for_fuzzy: int,
    anchor_score_floor: int,
    concept_score_floor: int,
    window_hours: int,
) -> tuple[str, ...]:
    reasons: list[str] = []
    if comparison.marker_conflicts:
        reasons.append("marker_conflict")
    if comparison.action_conflicts:
        reasons.append("action_conflict")
    if comparison.time_delta_hours > window_hours:
        reasons.append("outside_time_window")
    if comparison.final_score < concept_score_floor:
        reasons.append("concept_score_below_floor")
    if "rail_transit" not in comparison.shared_domains:
        reasons.append("no_shared_rail_transit_domain")
    if "service_opening" not in comparison.shared_events:
        reasons.append("no_shared_service_opening_event")
    if len(comparison.shared_anchors) < 2:
        reasons.append("insufficient_shared_anchors")
    distinctive = comparison.distinctive_anchors
    if not distinctive:
        reasons.append("no_distinctive_anchor")
    elif len(distinctive) == 1 and len(distinctive[0]) < 7:
        reasons.append("distinctive_anchor_too_short")
    if comparison.final_score < anchor_score_floor:
        reasons.append("anchor_score_below_floor")
    if len(comparison.shared_anchors) < 4:
        reasons.append("insufficient_anchor_rich_anchors")
    if comparison.input_text_length < min_text_length_for_fuzzy:
        reasons.append("input_text_too_short")
    if comparison.candidate_text_length < min_text_length_for_fuzzy:
        reasons.append("candidate_text_too_short")
    return tuple(reasons)


def find_paraphrase_candidate_diagnostics(
    session: Session,
    article: Article,
) -> ParaphraseSearchResult:
    window_hours = get_int_setting(
        session, "paraphrase_candidate_window_hours", 12
    )
    event_time = article_event_time(article)
    since = event_time - timedelta(hours=window_hours)
    until = event_time + timedelta(hours=window_hours)
    clusters = _candidate_clusters(session, article, since, until)
    if not clusters:
        return ParaphraseSearchResult(None, None, "no_candidate_in_window")
    min_length = get_int_setting(session, "min_text_length_for_fuzzy", 100)
    anchor_floor = get_int_setting(
        session, "paraphrase_anchor_score_floor", 55
    )
    concept_floor = get_int_setting(
        session, "paraphrase_concept_score_floor", 40
    )
    accepted: list[ParaphraseCandidate] = []
    rejected: list[ParaphraseCandidateEvaluation] = []
    for cluster in clusters:
        for candidate in _cluster_articles(
            session, cluster, article, since, until
        ):
            score = score_article_pair(article, candidate)
            comparison = compare_article_paraphrase_evidence(
                article,
                candidate,
                title_score=score.title_score,
                full_text_score=score.full_text_score,
                final_score=score.final_score,
                time_delta_hours=_time_delta_hours(article, candidate),
            )
            acceptance = evaluate_paraphrase_acceptance(
                comparison,
                min_text_length_for_fuzzy=min_length,
                anchor_score_floor=anchor_floor,
                concept_score_floor=concept_floor,
                window_hours=window_hours,
            )
            if acceptance is None:
                rejected.append(ParaphraseCandidateEvaluation(
                    cluster, candidate, comparison,
                    _paraphrase_rejection_reasons(
                        comparison,
                        min_text_length_for_fuzzy=min_length,
                        anchor_score_floor=anchor_floor,
                        concept_score_floor=concept_floor,
                        window_hours=window_hours,
                    ),
                ))
            else:
                accepted.append(ParaphraseCandidate(
                    cluster, candidate, comparison, acceptance
                ))
    accepted.sort(key=_paraphrase_candidate_rank)
    rejected.sort(key=_paraphrase_rejected_rank)
    return ParaphraseSearchResult(
        accepted[0] if accepted else None,
        None if accepted else (rejected[0] if rejected else None),
        None if accepted else "insufficient_paraphrase_evidence",
    )


def _paraphrase_candidate_rank(
    item: ParaphraseCandidate,
) -> tuple[float | int | str, ...]:
    concept = item.acceptance.mode.value == "concept_supported"
    comparison = item.comparison
    return (
        0 if concept else 1,
        -len(comparison.shared_events),
        -len(comparison.shared_domains),
        -len(comparison.distinctive_anchors),
        -len(comparison.shared_anchors),
        -comparison.final_score,
        -comparison.full_text_score,
        comparison.time_delta_hours,
        -article_event_time(item.article).timestamp(),
        item.article.id,
    )


def _paraphrase_rejected_rank(
    item: ParaphraseCandidateEvaluation,
) -> tuple[float | int | str, ...]:
    comparison = item.comparison
    return (
        len(comparison.marker_conflicts),
        len(comparison.action_conflicts),
        -len(comparison.shared_events),
        -len(comparison.shared_domains),
        -len(comparison.distinctive_anchors),
        -len(comparison.shared_anchors),
        -comparison.final_score,
        -comparison.full_text_score,
        comparison.time_delta_hours,
        -article_event_time(item.article).timestamp(),
        item.article.id,
    )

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
