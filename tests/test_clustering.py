import json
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
from app.services.cluster_service import (
    DecisionReason,
    DecisionTrace,
    cluster_articles,
)
from app.services.deduplicator import ExactCandidate, find_exact_match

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


@pytest.mark.parametrize(
    ("match_type", "shared"),
    [("exact_url", "url"), ("exact_hash", "hash")],
)
def test_exact_candidate_and_trace_provenance(
    session: Session, match_type: str, shared: str
) -> None:
    old = add_article(
        session,
        1,
        NOW - timedelta(hours=2),
        url="https://example.test/shared"
        if shared == "url"
        else "https://example.test/old",
        text_hash="same" if shared == "hash" else "old-hash",
    )
    traces: list[DecisionTrace] = []
    cluster_articles(session, decision_traces=traces)
    membership = memberships(session)[0]
    new = add_article(
        session,
        2,
        NOW,
        url="https://example.test/shared"
        if shared == "url"
        else "https://example.test/new",
        text_hash="same" if shared == "hash" else "new-hash",
    )

    candidate = find_exact_match(session, new)

    assert isinstance(candidate, ExactCandidate)
    assert candidate.match_type == match_type
    assert candidate.article is old
    assert candidate.cluster.id == membership.cluster_id
    assert candidate.time_delta_hours == 2.0

    cluster_articles(session, decision_traces=traces)
    trace = traces[-1]
    assert trace.candidate_article_id == old.external_id
    assert trace.candidate_cluster_id == membership.cluster_id
    assert trace.time_delta_hours == 2.0
    assert trace.title_score is not None
    assert trace.full_text_score is not None
    assert trace.final_score == 100.0
    assert trace.decision_reason == DecisionReason(match_type)
    assert trace.decision == "matched"


def test_exact_url_has_priority_over_hash(session: Session) -> None:
    url_article = add_article(
        session,
        1,
        NOW - timedelta(hours=2),
        url="https://example.test/shared",
        text_hash="url-hash",
    )
    cluster_articles(session)
    add_article(
        session,
        2,
        NOW - timedelta(hours=1),
        url="https://example.test/hash-candidate",
        text_hash="shared-hash",
    )
    cluster_articles(session)
    new = add_article(
        session,
        3,
        NOW,
        url="https://example.test/shared",
        text_hash="shared-hash",
    )

    candidate = find_exact_match(session, new)

    assert candidate is not None
    assert candidate.match_type == "exact_url"
    assert candidate.article is url_article


def test_stable_permalink_ignores_content(session: Session) -> None:
    url = "https://example.test/articles/report"
    add_article(session, 1, NOW - timedelta(hours=1), url=url, text="a " * 60)
    cluster_articles(session)
    add_article(session, 2, NOW, url=url, text="z " * 60)

    cluster_articles(session)

    membership = memberships(session)[1]
    assert membership.match_type == "exact_url"
    assert membership.similarity_score == 100.0


def test_reusable_url_accepts_similar_content(session: Session) -> None:
    url = "https://example.test/live"
    text = "harbor fire closes central station " * 8
    old = add_article(session, 1, NOW - timedelta(hours=1), url=url, text=text)
    old.normalized_title = "harbor fire closes central station"
    session.commit()
    cluster_articles(session)
    new = add_article(session, 2, NOW, url=url, text=text + " update")
    new.normalized_title = "harbor fire closes central station update"
    session.commit()
    traces: list[DecisionTrace] = []

    cluster_articles(session, decision_traces=traces)

    membership = memberships(session)[1]
    trace = traces[0]
    assert membership.match_type == "reusable_url"
    assert membership.similarity_score == trace.final_score
    assert trace.reusable_url_guard is not None
    assert trace.reusable_url_guard.outcome == "accepted"
    assert trace.decision_reason == (
        DecisionReason.REUSABLE_URL_CONTENT_ACCEPTED
    )


def test_reusable_url_rejection_continues_to_fuzzy(session: Session) -> None:
    url = "https://example.test/live"
    add_article(session, 1, NOW - timedelta(hours=2), url=url, text="x " * 60)
    cluster_articles(session)
    fuzzy = add_article(
        session,
        2,
        NOW - timedelta(hours=1),
        url="https://example.test/report",
        text="harbor fire closes central station " * 8,
    )
    fuzzy.normalized_title = "harbor fire closes central station"
    session.commit()
    cluster_articles(session)
    new = add_article(
        session,
        3,
        NOW,
        url=url,
        text="harbor fire closes central station update " * 8,
    )
    new.normalized_title = "harbor fire closes central station update"
    session.commit()
    traces: list[DecisionTrace] = []

    cluster_articles(session, decision_traces=traces)

    trace = traces[0]
    assert memberships(session)[2].match_type == "fuzzy_title"
    assert trace.candidate_article_id == fuzzy.external_id
    assert trace.reusable_url_guard is not None
    assert trace.reusable_url_guard.candidate_article_id == "1"
    assert trace.reusable_url_guard.outcome == "rejected"


def test_decision_trace_is_json_compatible_and_stable() -> None:
    trace = DecisionTrace(
        article_id="article",
        decision="new_cluster",
        decision_reason=DecisionReason.SHORT_INPUT_TEXT,
        match_type="new_cluster",
        candidate_cluster_id=None,
        candidate_article_id=None,
        title_score=None,
        full_text_score=None,
        final_score=None,
        threshold=82,
        time_delta_hours=None,
        text_length=5,
    )

    serialized = trace.to_dict()

    assert serialized["decision_reason"] == "short_input_text"
    expected_fields = [
        field.name for field in trace.__dataclass_fields__.values()
    ]
    assert list(serialized) == expected_fields
    assert json.loads(json.dumps(serialized, sort_keys=True)) == serialized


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


def test_short_text_exact_hash_precedes_evidence_search(
    session: Session,
) -> None:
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

    assert memberships(session)[1].match_type == "exact_hash"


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
