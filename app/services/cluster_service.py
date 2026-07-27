from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Article, ClusterArticle, StoryCluster
from app.services.deduplicator import (
    article_event_time,
    article_text,
    find_best_fuzzy_candidate,
    find_exact_match,
    fuzzy_threshold,
)
from app.services.settings_service import get_int_setting


def cluster_articles(
    session: Session, decision_traces: list[dict[str, object]] | None = None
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
        trace: dict[str, object] = {
            "article_id": article.external_id or str(article.id),
            "decision": "new_cluster",
            "match_type": "new_cluster",
            "candidate_cluster_id": None,
            "candidate_article_id": None,
            "title_score": None,
            "full_text_score": None,
            "final_score": None,
            "threshold": threshold,
            "time_delta_hours": None,
            "text_length": len(article_text(article)),
            "rejection_reason": "new_cluster",
        }
        exact = find_exact_match(session, article)
        if exact is not None:
            cluster, match_type = exact
            score = 100.0
            trace.update(
                decision="matched",
                match_type=match_type,
                candidate_cluster_id=cluster.id,
                final_score=score,
                rejection_reason=match_type,
            )
        else:
            minimum = get_int_setting(
                session, "min_text_length_for_fuzzy", 100
            )
            candidate = find_best_fuzzy_candidate(session, article)
            if candidate is not None:
                trace.update(
                    candidate_cluster_id=candidate.cluster.id,
                    candidate_article_id=(
                        candidate.article.external_id
                        or str(candidate.article.id)
                    ),
                    title_score=candidate.title_score,
                    full_text_score=candidate.full_text_score,
                    final_score=candidate.final_score,
                    time_delta_hours=abs(
                        (
                            article_event_time(article)
                            - article_event_time(candidate.article)
                        ).total_seconds()
                        / 3600
                    ),
                )
            if candidate is not None and candidate.final_score >= threshold:
                cluster = candidate.cluster
                score = candidate.final_score
                match_type = "fuzzy_title"
                trace.update(
                    decision="matched",
                    match_type=match_type,
                    rejection_reason="fuzzy_accepted",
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
                if len(article_text(article)) < minimum:
                    reason = "short_text"
                elif candidate is None:
                    reason = "no_candidate_in_window"
                else:
                    reason = "below_threshold"
                trace["rejection_reason"] = reason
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
            decision_traces.append(trace)
        processed += 1
    session.commit()
    return processed
