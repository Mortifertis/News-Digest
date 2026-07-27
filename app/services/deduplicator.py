from datetime import UTC, datetime, timedelta

from rapidfuzz import fuzz
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.db.models import Article, ClusterArticle, StoryCluster
from app.services.settings_service import get_int_setting


def article_text(article: Article) -> str:
    return f"{article.normalized_title} {article.normalized_summary}".strip()


def article_event_time(article: Article) -> datetime:
    """Return the time at which an article's reported event occurred."""
    return article.published_at or article.created_at or datetime.now(UTC)


def article_event_time_expression() -> ColumnElement[datetime]:
    """Build the database expression equivalent of ``article_event_time``."""
    return func.coalesce(Article.published_at, Article.created_at)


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
) -> tuple[StoryCluster, str] | None:
    cluster = session.scalar(
        _exact_duplicate_query(
            session,
            article,
            field=Article.canonical_url,
            value=article.canonical_url,
            window_setting="exact_url_window_hours",
            default_window=720,
        )
        .with_only_columns(StoryCluster)
        .join(StoryCluster, StoryCluster.id == ClusterArticle.cluster_id)
    )
    if cluster is not None:
        return cluster, "exact_url"

    min_length = get_int_setting(session, "min_text_length_for_fuzzy", 100)
    if len(article_text(article)) < min_length:
        return None
    cluster = session.scalar(
        _exact_duplicate_query(
            session,
            article,
            field=Article.text_hash,
            value=article.text_hash,
            window_setting="exact_hash_window_hours",
            default_window=72,
        )
        .with_only_columns(StoryCluster)
        .join(StoryCluster, StoryCluster.id == ClusterArticle.cluster_id)
    )
    if cluster is None:
        return None
    return cluster, "exact_hash"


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


def find_fuzzy_cluster(
    session: Session, article: Article
) -> tuple[StoryCluster, float] | None:
    window_hours = get_int_setting(session, "fuzzy_candidate_window_hours", 72)
    event_time = article_event_time(article)
    since = event_time - timedelta(hours=window_hours)
    until = event_time + timedelta(hours=window_hours)
    best_cluster = None
    best_score = 0.0
    new_text = article_text(article)
    min_length = get_int_setting(session, "min_text_length_for_fuzzy", 100)
    if len(new_text) < min_length:
        return None

    for cluster in _candidate_clusters(session, article, since, until):
        cluster_best_score = 0.0
        for candidate in _cluster_articles(
            session, cluster, article, since, until
        ):
            candidate_text = article_text(candidate)
            if len(candidate_text) < min_length:
                continue
            score = max(
                float(fuzz.token_set_ratio(new_text, candidate_text)),
                float(
                    fuzz.token_set_ratio(
                        article.normalized_title,
                        candidate.normalized_title,
                    )
                ),
            )
            cluster_best_score = max(cluster_best_score, score)
        if cluster_best_score > best_score:
            best_cluster = cluster
            best_score = cluster_best_score

    threshold = get_int_setting(
        session,
        f"fuzzy_threshold_{article.language}",
        get_int_setting(session, "fuzzy_threshold_default", 82),
    )
    if best_cluster is None or best_score < threshold:
        return None
    return best_cluster, best_score
