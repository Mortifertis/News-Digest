from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.models import (
    Article,
    Base,
    ClusterArticle,
    FeedSubscription,
    NewsSource,
    StoryCluster,
)
from app.evaluation.real_data_review import (
    RealReviewError,
    ReviewStatus,
    load_and_validate_real_review_labels,
    make_review_articles,
    select_real_review_articles,
    stable_review_article_id,
)
from app.services.normalizer import normalize_article_fields


def _session() -> Session:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return Session(engine, expire_on_commit=False)


def _article(session: Session, title: str, *, language: str = "en") -> Article:
    source = session.scalar(select(NewsSource).limit(1))
    if source is None:
        source = NewsSource(
            name="synthetic-source",
            language=language,
            country="test",
            homepage_url="https://source.invalid",
        )
        session.add(source)
        session.flush()
    feed = FeedSubscription(
        source_id=source.id,
        title=f"synthetic-feed-{title}",
        feed_url=f"https://source.invalid/{title}.xml",
        category="test",
        language=language,
    )
    session.add(feed)
    session.flush()
    fields = normalize_article_fields(
        title,
        "Synthetic summary for exporter tests.",
        f"https://source.invalid/{title}",
    )
    article = Article(
        source_id=source.id,
        feed_id=feed.id,
        external_id=title,
        published_at=datetime(2026, 1, 1, 10, tzinfo=UTC),
        language=language,
        raw_payload_json='{"not_exported": true}',
        **fields,
    )
    session.add(article)
    session.flush()
    cluster = StoryCluster(
        title=title,
        lead_article_id=article.id,
        language=language,
        first_seen_at=article.published_at,
        last_seen_at=article.published_at,
    )
    session.add(cluster)
    session.flush()
    session.add(
        ClusterArticle(
            cluster_id=cluster.id,
            article_id=article.id,
            similarity_score=100.0,
            match_type="new_cluster",
        )
    )
    session.commit()
    return article


def test_stable_review_article_id_is_deterministic() -> None:
    with _session() as session:
        article = _article(session, "alpha")

        assert stable_review_article_id(article).startswith("real-")
        assert stable_review_article_id(article) == stable_review_article_id(
            article
        )


def test_select_real_review_articles_filters_languages() -> None:
    with _session() as session:
        english = _article(session, "english", language="en")
        _article(session, "french", language="fr")

        selected = select_real_review_articles(
            session,
            latest_articles=2,
            created_from=None,
            created_to=None,
            fetch_run_id=None,
            languages=("en",),
            max_articles=2,
        )

        assert selected == (english,)


def test_select_real_review_articles_rejects_unknown_language() -> None:
    with _session() as session:
        _article(session, "english", language="en")

        with pytest.raises(RealReviewError, match="unknown languages"):
            select_real_review_articles(
                session,
                latest_articles=1,
                created_from=None,
                created_to=None,
                fetch_run_id=None,
                languages=("ru",),
                max_articles=1,
            )


def test_labels_require_story_id_for_labeled_rows(tmp_path) -> None:
    with _session() as session:
        articles = make_review_articles(session, (_article(session, "one"),))
    labels = tmp_path / "labels.tsv"
    labels.write_text(
        "article_id\tpublished_at\tlanguage\tsource_name\ttitle\t"
        "predicted_cluster_id\treview_status\texpected_story_id\tnotes\n"
        f"{articles[0].review_article_id}\t{articles[0].published_at}\t"
        f"{articles[0].language}\t{articles[0].source_name}\t"
        f"{articles[0].title}\t{articles[0].predicted_cluster_id}\t"
        f"{ReviewStatus.LABELED.value}\t\t\n",
        encoding="utf-8",
    )

    with pytest.raises(RealReviewError, match="expected_story_id"):
        load_and_validate_real_review_labels(articles, labels)
