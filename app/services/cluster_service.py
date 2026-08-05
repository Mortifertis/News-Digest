from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Article, ClusterArticle, StoryCluster
from app.services.action_evidence import ActionComparison
from app.services.deduplicator import (
    SHORT_TEXT_MARKER_SCORE_FLOOR,
    ExactSearchResult,
    FuzzyCandidate,
    FuzzyCandidateEvaluation,
    ParaphraseCandidate,
    ParaphraseCandidateEvaluation,
    ReusableUrlGuardDecision,
    ShortTextCandidate,
    ShortTextCandidateEvaluation,
    article_text,
    decide_fuzzy_match,
    find_exact_match_diagnostics,
    find_fuzzy_candidate_diagnostics,
    find_paraphrase_candidate_diagnostics,
    find_short_text_candidate_diagnostics,
    fuzzy_threshold,
    score_article_pair,
)
from app.services.settings_service import get_int_setting


class DecisionReason(StrEnum):
    NEW_CLUSTER = "new_cluster"
    EXACT_URL = "exact_url"
    EXACT_HASH = "exact_hash"
    FUZZY_ACCEPTED = "fuzzy_accepted"
    SHORT_INPUT_TEXT = "short_input_text"
    NO_CANDIDATE_IN_WINDOW = "no_candidate_in_window"
    ALL_CANDIDATES_TOO_SHORT = "all_candidates_too_short"
    BELOW_THRESHOLD = "below_threshold"
    REUSABLE_URL_CONTENT_ACCEPTED = "reusable_url_content_accepted"
    REUSABLE_URL_CONTENT_REJECTED = "reusable_url_content_rejected"
    SHORT_TITLE_ACCEPTED = "short_title_accepted"
    SHORT_TITLE_TOO_SHORT = "short_title_too_short"
    SHORT_TEXT_INSUFFICIENT_EVIDENCE = "short_text_insufficient_evidence"
    SHORT_TEXT_NO_CANDIDATE_IN_WINDOW = "short_text_no_candidate_in_window"
    REUSABLE_URL_MARKER_CONFLICT = "reusable_url_marker_conflict"
    FUZZY_MARKER_CONFLICT = "fuzzy_marker_conflict"
    REUSABLE_URL_ACTION_CONFLICT = "reusable_url_action_conflict"
    REUSABLE_URL_EVIDENCE_CONFLICT = "reusable_url_evidence_conflict"
    SHORT_TEXT_ACTION_CONFLICT = "short_text_action_conflict"
    FUZZY_ACTION_CONFLICT = "fuzzy_action_conflict"
    FUZZY_EVIDENCE_CONFLICT = "fuzzy_evidence_conflict"
    PARAPHRASE_ACCEPTED = "paraphrase_accepted"


@dataclass(frozen=True)
class ActionEvidenceTrace:
    input_states: tuple[str, ...]
    candidate_states: tuple[str, ...]
    shared_states: tuple[str, ...]
    conflicts: tuple[str, ...]
    input_ambiguous_families: tuple[str, ...]
    candidate_ambiguous_families: tuple[str, ...]


@dataclass(frozen=True)
class ReusableUrlGuardTrace:
    candidate_cluster_id: int
    candidate_article_id: str
    title_score: float
    full_text_score: float
    final_score: float
    shared_anchors: tuple[str, ...]
    shared_anchor_count: int
    threshold: int
    outcome: Literal["accepted", "rejected"]
    input_markers: tuple[str, ...]
    candidate_markers: tuple[str, ...]
    shared_identity_markers: tuple[str, ...]
    conflicting_marker_categories: tuple[str, ...]
    shared_numbers: tuple[str, ...]
    differing_numbers: tuple[str, ...]
    action_evidence: ActionEvidenceTrace
    rejection_reasons: tuple[str, ...]


@dataclass(frozen=True)
class FuzzyMarkerTrace:
    candidate_cluster_id: int
    candidate_article_id: str
    input_markers: tuple[str, ...]
    candidate_markers: tuple[str, ...]
    shared_identity_markers: tuple[str, ...]
    conflicting_marker_categories: tuple[str, ...]
    shared_numbers: tuple[str, ...]
    differing_numbers: tuple[str, ...]
    outcome: Literal["compatible", "conflict"]
    action_evidence: ActionEvidenceTrace
    rejection_reasons: tuple[str, ...]


@dataclass(frozen=True)
class ShortTextTrace:
    candidate_cluster_id: int | None
    candidate_article_id: str | None
    title_score: float | None
    shared_anchors: tuple[str, ...]
    shared_markers: tuple[str, ...]
    conflicting_marker_categories: tuple[str, ...]
    high_title_threshold: int
    marker_supported_floor: int
    effective_threshold: float | None
    acceptance_mode: Literal["high_title", "marker_supported"] | None
    rejection_reasons: tuple[str, ...]
    outcome: Literal["accepted", "rejected"]
    action_evidence: ActionEvidenceTrace


def _action_trace(comparison: ActionComparison) -> ActionEvidenceTrace:
    def states(profile):
        return tuple(
            f"{item.family.value}:{item.state.value}"
            for item in profile.resolved_states
        )

    return ActionEvidenceTrace(
        input_states=states(comparison.input_profile),
        candidate_states=states(comparison.candidate_profile),
        shared_states=comparison.shared_states,
        conflicts=tuple(
            f"{item.family.value}:{item.input_state.value}->"
            f"{item.candidate_state.value}"
            for item in comparison.conflicts
        ),
        input_ambiguous_families=tuple(
            item.value
            for item in comparison.input_profile.ambiguous_families
        ),
        candidate_ambiguous_families=tuple(
            item.value
            for item in comparison.candidate_profile.ambiguous_families
        ),
    )




@dataclass(frozen=True)
class ParaphraseEvidenceTrace:
    candidate_cluster_id: int | None
    candidate_article_id: str | None
    title_score: float | None
    full_text_score: float | None
    final_score: float | None
    time_delta_hours: float | None
    input_domains: tuple[str, ...]
    candidate_domains: tuple[str, ...]
    shared_domains: tuple[str, ...]
    input_events: tuple[str, ...]
    candidate_events: tuple[str, ...]
    shared_events: tuple[str, ...]
    shared_anchors: tuple[str, ...]
    distinctive_anchors: tuple[str, ...]
    marker_conflicts: tuple[str, ...]
    action_conflicts: tuple[str, ...]
    acceptance_mode: str | None
    effective_score_floor: float | None
    rejection_reasons: tuple[str, ...]
    outcome: Literal["accepted", "rejected"]


@dataclass(frozen=True)
class DecisionTrace:
    article_id: str
    decision: Literal["matched", "new_cluster"]
    decision_reason: DecisionReason
    match_type: str
    candidate_cluster_id: int | None
    candidate_article_id: str | None
    title_score: float | None
    full_text_score: float | None
    final_score: float | None
    threshold: int
    time_delta_hours: float | None
    text_length: int
    reusable_url_guard: ReusableUrlGuardTrace | None = None
    short_text_evidence: ShortTextTrace | None = None
    fuzzy_marker_evidence: FuzzyMarkerTrace | None = None
    paraphrase_evidence: ParaphraseEvidenceTrace | None = None

    def to_dict(self) -> dict[str, object]:
        """Return a deterministic, JSON-compatible representation."""
        return asdict(self)


def _article_identifier(article: Article) -> str:
    return article.external_id or str(article.id)


def _guard_trace(
    guard: ReusableUrlGuardDecision | None,
) -> ReusableUrlGuardTrace | None:
    if guard is None:
        return None
    markers = guard.marker_evidence
    comparison = markers.comparison
    return ReusableUrlGuardTrace(
        candidate_cluster_id=guard.candidate.cluster.id,
        candidate_article_id=_article_identifier(guard.candidate.article),
        title_score=guard.score.title_score,
        full_text_score=guard.score.full_text_score,
        final_score=guard.score.final_score,
        shared_anchors=guard.shared_anchors,
        shared_anchor_count=guard.shared_anchor_count,
        threshold=guard.threshold,
        outcome=guard.outcome.value,
        input_markers=markers.input_markers.values,
        candidate_markers=markers.candidate_markers.values,
        shared_identity_markers=comparison.shared_identity_markers,
        conflicting_marker_categories=tuple(
            category.value for category in comparison.conflicting_categories
        ),
        shared_numbers=comparison.shared_numbers,
        differing_numbers=comparison.differing_numbers,
        action_evidence=_action_trace(guard.action_comparison),
        rejection_reasons=guard.rejection_reasons,
    )


def _fuzzy_marker_trace(
    candidate: FuzzyCandidate | None,
    rejected: FuzzyCandidateEvaluation | None,
) -> FuzzyMarkerTrace | None:
    evaluated = candidate or rejected
    if evaluated is None:
        return None
    markers = evaluated.marker_evidence
    comparison = markers.comparison
    return FuzzyMarkerTrace(
        candidate_cluster_id=evaluated.cluster.id,
        candidate_article_id=_article_identifier(evaluated.article),
        input_markers=markers.input_markers.values,
        candidate_markers=markers.candidate_markers.values,
        shared_identity_markers=comparison.shared_identity_markers,
        conflicting_marker_categories=tuple(
            category.value for category in comparison.conflicting_categories
        ),
        shared_numbers=comparison.shared_numbers,
        differing_numbers=comparison.differing_numbers,
        outcome="compatible" if candidate else "conflict",
        action_evidence=_action_trace(evaluated.action_comparison),
        rejection_reasons=(
            () if candidate else evaluated.rejection_reasons
        ),
    )


def _short_trace(
    candidate: ShortTextCandidate | None,
    best_rejected: ShortTextCandidateEvaluation | None,
    threshold: int,
    outcome: Literal["accepted", "rejected"],
) -> ShortTextTrace:
    evaluated = candidate or best_rejected
    evidence = candidate.evidence if candidate else best_rejected
    return ShortTextTrace(
        candidate_cluster_id=(evaluated.cluster.id if evaluated else None),
        candidate_article_id=(
            _article_identifier(evaluated.article) if evaluated else None
        ),
        title_score=(evidence.title_score if evidence else None),
        shared_anchors=(
            evidence.shared_anchors if evidence else ()
        ),
        shared_markers=(
            evidence.shared_markers if evidence else ()
        ),
        conflicting_marker_categories=(
            evidence.conflicting_marker_categories if evidence else ()
        ),
        high_title_threshold=threshold,
        marker_supported_floor=SHORT_TEXT_MARKER_SCORE_FLOOR,
        effective_threshold=(
            evidence.effective_threshold if evidence else None
        ),
        acceptance_mode=(
            evidence.acceptance_mode.value
            if evidence and evidence.acceptance_mode
            else None
        ),
        rejection_reasons=(
            best_rejected.rejection_reasons if best_rejected else ()
        ),
        outcome=outcome,
        action_evidence=(
            _action_trace(evidence.action_comparison)
            if evidence
            else ActionEvidenceTrace((), (), (), (), (), ())
        ),
    )



def _profile_values(profile, field: str) -> tuple[str, ...]:
    return tuple(sorted({item.value for item in getattr(profile, field)}))


def _paraphrase_trace(
    candidate: ParaphraseCandidate | None,
    best_rejected: ParaphraseCandidateEvaluation | None,
    outcome: Literal["accepted", "rejected"],
) -> ParaphraseEvidenceTrace | None:
    evaluated = candidate or best_rejected
    if evaluated is None:
        return None
    comparison = evaluated.comparison
    return ParaphraseEvidenceTrace(
        candidate_cluster_id=evaluated.cluster.id,
        candidate_article_id=_article_identifier(evaluated.article),
        title_score=comparison.title_score,
        full_text_score=comparison.full_text_score,
        final_score=comparison.final_score,
        time_delta_hours=comparison.time_delta_hours,
        input_domains=_profile_values(comparison.input_profile, "domains"),
        candidate_domains=_profile_values(
            comparison.candidate_profile, "domains"
        ),
        shared_domains=comparison.shared_domains,
        input_events=_profile_values(comparison.input_profile, "events"),
        candidate_events=_profile_values(
            comparison.candidate_profile, "events"
        ),
        shared_events=comparison.shared_events,
        shared_anchors=comparison.shared_anchors,
        distinctive_anchors=comparison.distinctive_anchors,
        marker_conflicts=comparison.marker_conflicts,
        action_conflicts=comparison.action_conflicts,
        acceptance_mode=(
            candidate.acceptance.mode.value if candidate else None
        ),
        effective_score_floor=(
            candidate.acceptance.effective_score_floor if candidate else None
        ),
        rejection_reasons=(
            best_rejected.rejection_reasons if best_rejected else ()
        ),
        outcome=outcome,
    )

def cluster_articles(
    session: Session,
    decision_traces: list[DecisionTrace] | None = None,
) -> int:
    articles = session.scalars(
        select(Article)
        .outerjoin(ClusterArticle, ClusterArticle.article_id == Article.id)
        .where(ClusterArticle.id.is_(None))
        .order_by(Article.published_at.nulls_last(), Article.created_at)
    ).all()
    processed = 0
    for article in articles:
        threshold = fuzzy_threshold(session, article)
        trace_values: dict[str, object] = {
            "article_id": _article_identifier(article),
            "decision": "new_cluster",
            "decision_reason": DecisionReason.NEW_CLUSTER,
            "match_type": "new_cluster",
            "candidate_cluster_id": None,
            "candidate_article_id": None,
            "title_score": None,
            "full_text_score": None,
            "final_score": None,
            "threshold": threshold,
            "time_delta_hours": None,
            "text_length": len(article_text(article)),
            "reusable_url_guard": None,
            "short_text_evidence": None,
            "fuzzy_marker_evidence": None,
            "paraphrase_evidence": None,
        }
        exact_search: ExactSearchResult = find_exact_match_diagnostics(
            session, article
        )
        exact = exact_search.candidate
        trace_values["reusable_url_guard"] = _guard_trace(
            exact_search.reusable_url_guard
        )
        if exact is not None:
            cluster = exact.cluster
            match_type = exact.match_type
            score = (
                exact_search.reusable_url_guard.score.final_score
                if exact.match_type == "reusable_url"
                and exact_search.reusable_url_guard is not None
                else 100.0
            )
            pair_score = score_article_pair(article, exact.article)
            reason = (
                DecisionReason.REUSABLE_URL_CONTENT_ACCEPTED
                if exact.match_type == "reusable_url"
                else DecisionReason(exact.match_type)
            )
            trace_values.update(
                decision="matched",
                decision_reason=reason,
                match_type=match_type,
                candidate_cluster_id=cluster.id,
                candidate_article_id=_article_identifier(exact.article),
                title_score=pair_score.title_score,
                full_text_score=pair_score.full_text_score,
                final_score=score,
                time_delta_hours=exact.time_delta_hours,
            )
        else:
            is_short = trace_values["text_length"] < get_int_setting(
                session, "min_text_length_for_fuzzy", 100
            )
            short_reason = None
            short_candidate = None
            short_search = None
            if is_short:
                short_search = find_short_text_candidate_diagnostics(
                    session, article
                )
                short_candidate = short_search.candidate
                short_reason = short_search.absence_reason
                short_threshold = get_int_setting(
                    session, "short_text_title_similarity_threshold", 95
                )
                trace_values["short_text_evidence"] = _short_trace(
                    short_candidate,
                    short_search.best_rejected,
                    short_threshold,
                    "accepted" if short_candidate else "rejected",
                )
            if short_candidate is not None:
                cluster = short_candidate.cluster
                score = short_candidate.evidence.title_score
                match_type = "short_title"
                trace_values.update(
                    decision="matched",
                    decision_reason=DecisionReason.SHORT_TITLE_ACCEPTED,
                    match_type=match_type,
                    candidate_cluster_id=cluster.id,
                    candidate_article_id=_article_identifier(
                        short_candidate.article
                    ),
                    title_score=score,
                    full_text_score=None,
                    final_score=score,
                    time_delta_hours=short_candidate.time_delta_hours,
                )
            else:
                cluster = None
            if is_short:
                candidate = None
                best_rejected = None
                absence_reason = None
            else:
                search = find_fuzzy_candidate_diagnostics(session, article)
                candidate = search.candidate
                best_rejected = search.best_rejected
                absence_reason = search.absence_reason
                trace_values["fuzzy_marker_evidence"] = (
                    _fuzzy_marker_trace(candidate, best_rejected)
                )
            if candidate is not None:
                delta = article.published_at or article.created_at
                candidate_time = (
                    candidate.article.published_at
                    or candidate.article.created_at
                )
                time_delta = (
                    abs((delta - candidate_time).total_seconds()) / 3600
                )
                trace_values.update(
                    candidate_cluster_id=candidate.cluster.id,
                    candidate_article_id=_article_identifier(
                        candidate.article
                    ),
                    title_score=candidate.title_score,
                    full_text_score=candidate.full_text_score,
                    final_score=candidate.final_score,
                    time_delta_hours=time_delta,
                )
            fuzzy_decision = decide_fuzzy_match(candidate, threshold)
            if short_candidate is not None:
                pass
            elif fuzzy_decision is not None:
                cluster, score = fuzzy_decision
                match_type = "fuzzy_title"
                trace_values.update(
                    decision="matched",
                    match_type=match_type,
                    decision_reason=DecisionReason.FUZZY_ACCEPTED,
                )
            else:
                paraphrase_search = None
                paraphrase_candidate = None
                if not is_short:
                    paraphrase_search = find_paraphrase_candidate_diagnostics(
                        session, article
                    )
                    paraphrase_candidate = paraphrase_search.candidate
                    trace_values["paraphrase_evidence"] = _paraphrase_trace(
                        paraphrase_candidate,
                        paraphrase_search.best_rejected,
                        "accepted" if paraphrase_candidate else "rejected",
                    )
                if paraphrase_candidate is not None:
                    comparison = paraphrase_candidate.comparison
                    cluster = paraphrase_candidate.cluster
                    score = comparison.final_score
                    match_type = "paraphrase"
                    trace_values.update(
                        decision="matched",
                        decision_reason=DecisionReason.PARAPHRASE_ACCEPTED,
                        match_type=match_type,
                        candidate_cluster_id=cluster.id,
                        candidate_article_id=_article_identifier(
                            paraphrase_candidate.article
                        ),
                        title_score=comparison.title_score,
                        full_text_score=comparison.full_text_score,
                        final_score=comparison.final_score,
                        time_delta_hours=comparison.time_delta_hours,
                    )
                else:
                    seen = (
                        article.published_at
                        or article.created_at
                        or datetime.now(UTC)
                    )
                    cluster = StoryCluster(
                        title=article.title,
                        lead_article_id=article.id,
                        language=article.language,
                        first_seen_at=seen,
                        last_seen_at=seen,
                    )
                    session.add(cluster)
                    session.flush()
                    score = 100.0
                    match_type = "new_cluster"
                    reason = (
                        DecisionReason.BELOW_THRESHOLD
                        if candidate is not None
                        else (
                        DecisionReason.SHORT_TEXT_ACTION_CONFLICT
                        if short_search is not None
                        and short_search.best_rejected is not None
                        and "action_conflict" in short_search.best_rejected
                        .rejection_reasons
                        else DecisionReason(short_reason)
                        if short_reason is not None
                        else DecisionReason.FUZZY_ACTION_CONFLICT
                        if absence_reason == "all_candidates_action_conflict"
                        else DecisionReason.FUZZY_EVIDENCE_CONFLICT
                        if absence_reason == "all_candidates_evidence_conflict"
                        else DecisionReason.FUZZY_MARKER_CONFLICT
                        if absence_reason == "all_candidates_marker_conflict"
                        else DecisionReason.REUSABLE_URL_EVIDENCE_CONFLICT
                        if exact_search.reusable_url_guard is not None
                        and exact_search.reusable_url_guard.action_comparison
                        .conflicts
                        and exact_search.reusable_url_guard.marker_evidence
                        .comparison.conflicting_categories
                        else DecisionReason.REUSABLE_URL_ACTION_CONFLICT
                        if exact_search.reusable_url_guard is not None
                        and exact_search.reusable_url_guard.action_comparison
                        .conflicts
                        else DecisionReason.REUSABLE_URL_MARKER_CONFLICT
                        if exact_search.reusable_url_guard is not None
                        and exact_search.reusable_url_guard.marker_evidence
                        .comparison.conflicting_categories
                        else DecisionReason.REUSABLE_URL_CONTENT_REJECTED
                        if exact_search.reusable_url_guard is not None
                        else DecisionReason(
                            absence_reason
                            or DecisionReason.NO_CANDIDATE_IN_WINDOW
                        )
                        )
                    )
                    trace_values["decision_reason"] = reason
        seen_at = (
            article.published_at or article.created_at or datetime.now(UTC)
        )
        cluster.first_seen_at = min(cluster.first_seen_at, seen_at)
        cluster.last_seen_at = max(cluster.last_seen_at, seen_at)
        session.add(
            ClusterArticle(
                cluster_id=cluster.id,
                article_id=article.id,
                similarity_score=score,
                match_type=match_type,
            )
        )
        session.flush()
        if decision_traces is not None:
            decision_traces.append(DecisionTrace(**trace_values))
        processed += 1
    session.commit()
    return processed
