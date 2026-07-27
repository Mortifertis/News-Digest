from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.db.models import (
    AppSetting,
    Article,
    Base,
    ClusterArticle,
    FeedSubscription,
    NewsSource,
    StoryCluster,
)
from app.services.cluster_service import cluster_articles

NOW = datetime(2026, 7, 27, 12, tzinfo=UTC)
LONG_TEXT = " ".join(["deterministic", "international", "report"] * 8)


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as database_session:
        source = NewsSource(
            name="Test source",
            language="en",
            country="Test",
            homepage_url="https://example.test",
        )
        database_session.add(source)
        database_session.flush()
        feed = FeedSubscription(
            source_id=source.id,
            title="Test feed",
            feed_url="https://example.test/rss",
            category="test",
            language="en",
        )
        database_session.add(feed)
        database_session.commit()
        yield database_session


def add_article(
    session: Session,
    number: int,
    event_time: datetime | None,
    *,
    language: str = "en",
    url: str | None = None,
    text_hash: str | None = None,
    text: str = LONG_TEXT,
    created_at: datetime | None = None,
) -> Article:
    feed = session.scalar(select(FeedSubscription))
    article = Article(
        source_id=feed.source_id,
        feed_id=feed.id,
        external_id=str(number),
        title=f"Article {number}",
        summary=text,
        canonical_url=url or f"https://example.test/{number}",
        published_at=event_time,
        language=language,
        normalized_title=f"article {number}",
        normalized_summary=text,
        text_hash=text_hash or f"hash-{number}",
        raw_payload_json="{}",
        created_at=created_at or event_time or NOW,
    )
    session.add(article)
    session.commit()
    return article


def memberships(session: Session) -> list[ClusterArticle]:
    return list(
        session.scalars(select(ClusterArticle).order_by(ClusterArticle.id))
    )


def test_first_article_has_new_cluster_match_type(session: Session) -> None:
    add_article(session, 1, NOW)

    assert cluster_articles(session) == 1
    assert memberships(session)[0].match_type == "new_cluster"
    assert cluster_articles(session) == 0


@pytest.mark.parametrize(
    ("age", "expected_type", "cluster_count"),
    [
        (timedelta(hours=71), "exact_hash", 1),
        (timedelta(hours=73), "new_cluster", 2),
    ],
)
def test_exact_hash_window(
    session: Session,
    age: timedelta,
    expected_type: str,
    cluster_count: int,
) -> None:
    add_article(session, 1, NOW - age, text_hash="same")
    cluster_articles(session)
    add_article(session, 2, NOW, text_hash="same")

    assert cluster_articles(session) == 1
    assert memberships(session)[1].match_type == expected_type
    assert session.scalar(select(func.count(StoryCluster.id))) == cluster_count


@pytest.mark.parametrize(
    ("age", "expected_type", "cluster_count"),
    [
        (timedelta(days=29), "exact_url", 1),
        (timedelta(days=31), "new_cluster", 2),
    ],
)
def test_exact_url_window(
    session: Session,
    age: timedelta,
    expected_type: str,
    cluster_count: int,
) -> None:
    url = "https://example.test/shared"
    add_article(session, 1, NOW - age, url=url, text="alpha " * 30)
    cluster_articles(session)
    add_article(session, 2, NOW, url=url, text="omega " * 30)

    assert cluster_articles(session) == 1
    assert memberships(session)[1].match_type == expected_type
    assert session.scalar(select(func.count(StoryCluster.id))) == cluster_count


@pytest.mark.parametrize(
    ("setting", "url", "text_hash"),
    [
        ("exact_hash_window_hours", None, "same"),
        (
            "exact_url_window_hours",
            "https://example.test/shared",
            None,
        ),
    ],
)
def test_exact_windows_are_configurable(
    session: Session,
    setting: str,
    url: str | None,
    text_hash: str | None,
) -> None:
    session.add(AppSetting(key=setting, value="24"))
    session.add(
        AppSetting(key="fuzzy_candidate_window_hours", value="24")
    )
    session.commit()
    add_article(
        session,
        1,
        NOW - timedelta(hours=25),
        url=url,
        text_hash=text_hash,
        text="alpha " * 30,
    )
    cluster_articles(session)
    add_article(
        session,
        2,
        NOW,
        url=url,
        text_hash=text_hash,
        text="omega " * 30,
    )

    cluster_articles(session)

    assert memberships(session)[1].match_type == "new_cluster"
    assert session.scalar(select(func.count(StoryCluster.id))) == 2


def test_exact_matching_falls_back_to_created_at(session: Session) -> None:
    add_article(
        session,
        1,
        None,
        text_hash="same",
        created_at=NOW - timedelta(hours=73),
    )
    cluster_articles(session)
    add_article(session, 2, None, text_hash="same", created_at=NOW)

    cluster_articles(session)

    assert memberships(session)[1].match_type == "new_cluster"


def test_exact_matching_requires_same_language(session: Session) -> None:
    url = "https://example.test/shared"
    add_article(
        session,
        1,
        NOW - timedelta(hours=1),
        url=url,
        text_hash="same",
    )
    cluster_articles(session)
    add_article(
        session,
        2,
        NOW,
        language="fr",
        url=url,
        text_hash="same",
    )

    cluster_articles(session)

    assert memberships(session)[1].match_type == "new_cluster"


def test_short_text_does_not_exact_hash_match(session: Session) -> None:
    add_article(
        session,
        1,
        NOW - timedelta(hours=1),
        text="breaking",
        text_hash="same",
    )
    cluster_articles(session)
    add_article(session, 2, NOW, text="breaking", text_hash="same")

    cluster_articles(session)

    assert memberships(session)[1].match_type == "new_cluster"


def test_fuzzy_candidates_use_publication_time(session: Session) -> None:
    add_article(
        session,
        1,
        NOW - timedelta(days=10),
        text_hash="old-hash",
        created_at=NOW,
    )
    cluster_articles(session)
    add_article(session, 2, NOW, text_hash="current-hash")

    cluster_articles(session)

    assert memberships(session)[1].match_type == "new_cluster"
    assert session.scalar(select(func.count(StoryCluster.id))) == 2
