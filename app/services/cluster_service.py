from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Article, ClusterArticle, StoryCluster
from app.services.deduplicator import (
    find_exact_match,
    find_fuzzy_cluster,
)


def cluster_articles(session: Session) -> int:
    articles = session.scalars(
        select(Article)
        .outerjoin(ClusterArticle, ClusterArticle.article_id == Article.id)
        .where(ClusterArticle.id.is_(None))
        .order_by(Article.published_at.nulls_last(), Article.created_at)
    ).all()
    processed = 0
    for article in articles:
        exact = find_exact_match(session, article)
        if exact is not None:
            cluster, match_type = exact
            score = 100.0
        else:
            fuzzy = find_fuzzy_cluster(session, article)
            if fuzzy is not None:
                cluster, score = fuzzy
                match_type = "fuzzy_title"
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
        processed += 1
    session.commit()
    return processed
