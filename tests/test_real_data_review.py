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
    build_real_review_near_misses,
    load_and_validate_real_review_labels,
    make_review_articles,
    safe_external_article_url,
    select_real_review_articles,
    stable_review_article_id,
    validate_real_benchmark_output_path,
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


def test_stable_review_article_id_uses_created_at_fallback() -> None:
    with _session() as session:
        article = _article(session, "created-time")
        article.published_at = None
        article.external_id = None
        article.canonical_url = ""
        article.created_at = datetime(2026, 1, 2, 10, tzinfo=UTC)
        original = stable_review_article_id(article)

        article.created_at = datetime(2026, 1, 2, 11, tzinfo=UTC)

        assert stable_review_article_id(article) != original


@pytest.mark.parametrize(
    "value",
    (
        "javascript:alert(1)",
        "data:text/html,danger",
        "file:///etc/passwd",
        "ftp://example.com/story",
        "/relative/story",
        "https://example.com/",
        "https://user:password@example.com/story",
        "https://example.com/story\nmalicious",
        "https://example.com:invalid/story",
    ),
)
def test_safe_external_article_url_rejects_unsafe_values(value: str) -> None:
    assert safe_external_article_url(value) is None


@pytest.mark.parametrize(
    "value",
    (
        "https://example.com/story",
        "http://news.example.org/a?x=1",
    ),
)
def test_safe_external_article_url_accepts_article_links(value: str) -> None:
    assert safe_external_article_url(value) == value


def test_output_path_validation_resolves_aliases(tmp_path) -> None:
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()

    with pytest.raises(RealReviewError, match="collides"):
        validate_real_benchmark_output_path(
            snapshot,
            snapshot / "subdir" / ".." / "articles.jsonl",
        )
    with pytest.raises(RealReviewError, match="collides"):
        validate_real_benchmark_output_path(
            snapshot,
            snapshot / "." / "manifest.json",
        )

    expected = (snapshot / "results" / "baseline.jsonl").resolve()
    assert validate_real_benchmark_output_path(
        snapshot, snapshot / "results" / "baseline.jsonl"
    ) == expected


def test_output_path_validation_resolves_symlink(tmp_path) -> None:
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    labels = snapshot / "labels.tsv"
    labels.touch()
    link = tmp_path / "labels-link"
    try:
        link.symlink_to(labels)
    except (NotImplementedError, OSError) as error:
        pytest.skip(f"symlinks are not supported: {error}")

    with pytest.raises(RealReviewError, match="collides"):
        validate_real_benchmark_output_path(snapshot, link)


def test_empty_url_and_hash_do_not_select_near_miss() -> None:
    with _session() as session:
        left = _article(session, "empty-left")
        right = _article(session, "empty-right")
        left.canonical_url = right.canonical_url = ""
        left.text_hash = right.text_hash = ""
        left.title = left.normalized_title = "alpha"
        right.title = right.normalized_title = "omega"
        left.summary = right.summary = ""
        left.normalized_summary = right.normalized_summary = ""
        left.cluster_memberships = [
            session.scalar(
                select(ClusterArticle).where(
                    ClusterArticle.article_id == left.id
                )
            )
        ]
        right.cluster_memberships = [
            session.scalar(
                select(ClusterArticle).where(
                    ClusterArticle.article_id == right.id
                )
            )
        ]

        pairs = build_real_review_near_misses(
            (left, right),
            fuzzy_window_hours=24,
            paraphrase_window_hours=12,
            min_text_length_for_fuzzy=100,
            paraphrase_anchor_score_floor=100,
            paraphrase_concept_score_floor=100,
            score_floor=101,
            per_article_limit=3,
        )

        assert pairs == ()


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
