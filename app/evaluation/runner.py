from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.models import (
    Article,
    Base,
    ClusterArticle,
    FeedSubscription,
    NewsSource,
)
from app.evaluation.clustering_metrics import (
    ArticleAssignment,
    evaluate_assignments,
)
from app.services.cluster_service import cluster_articles
from app.services.normalizer import normalize_article_fields

REQUIRED_FIELDS = {
    "article_id",
    "expected_story_id",
    "language",
    "title",
    "summary",
    "canonical_url",
    "published_at",
}


def load_dataset(path: Path) -> list[dict[str, str]]:
    records: list[dict[str, str]] = []
    with path.open(encoding="utf-8") as dataset:
        for line_number, line in enumerate(dataset, 1):
            if not line.strip():
                continue
            record = json.loads(line)
            missing = REQUIRED_FIELDS - record.keys()
            if missing:
                names = ", ".join(sorted(missing))
                raise ValueError(
                    f"line {line_number}: missing fields: {names}"
                )
            records.append(record)
    if not records:
        raise ValueError("dataset must contain at least one article")
    return records


def run_evaluation(path: Path) -> dict[str, object]:
    records = load_dataset(path)
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        source = NewsSource(
            name="golden-dataset",
            language="multi",
            display_name="Golden dataset",
            country="test",
            homepage_url="https://benchmark.invalid",
        )
        session.add(source)
        session.flush()
        expected_by_database_id: dict[int, tuple[str, str]] = {}
        for index, record in enumerate(records):
            feed = FeedSubscription(
                source_id=source.id,
                title=f"benchmark-{index}",
                feed_url=f"https://benchmark.invalid/feed/{index}",
                category="benchmark",
                language=record["language"],
            )
            session.add(feed)
            session.flush()
            fields = normalize_article_fields(
                record["title"],
                record["summary"],
                record["canonical_url"],
            )
            article = Article(
                source_id=source.id,
                feed_id=feed.id,
                external_id=record["article_id"],
                published_at=datetime.fromisoformat(
                    record["published_at"].replace("Z", "+00:00")
                ),
                language=record["language"],
                raw_payload_json="{}",
                **fields,
            )
            session.add(article)
            session.flush()
            expected_by_database_id[article.id] = (
                record["article_id"],
                record["expected_story_id"],
            )
        session.commit()
        # SQLite returns timezone-naive values for DateTime columns. Expiring
        # inserted objects keeps all timestamps consistent with queried rows.
        session.expire_all()
        cluster_articles(session)
        memberships = session.execute(
            select(ClusterArticle).order_by(ClusterArticle.article_id)
        ).scalars()
        assignments = []
        for membership in memberships:
            article_id, story_id = expected_by_database_id[
                membership.article_id
            ]
            assignments.append(
                ArticleAssignment(
                    article_id=article_id,
                    expected_story_id=story_id,
                    predicted_cluster_id=membership.cluster_id,
                    language=membership.article.language,
                    similarity_score=membership.similarity_score,
                )
            )
    engine.dispose()
    return evaluate_assignments(assignments)


def format_report(result: dict[str, object]) -> str:
    lines = [
        f"Articles: {result['articles']}",
        f"Expected stories: {result['expected_stories']}",
        f"Predicted clusters: {result['predicted_clusters']}",
        f"Pairwise precision: {result['pairwise_precision']:.3f}",
        f"Pairwise recall: {result['pairwise_recall']:.3f}",
        f"Pairwise F1: {result['pairwise_f1']:.3f}",
        f"False merges: {result['false_merges']}",
        f"False splits: {result['false_splits']}",
        f"False-merge rate: {result['false_merge_rate']:.3%}",
    ]
    for language, metrics in result["by_language"].items():
        lines.append(
            f"Language {language}: precision "
            f"{metrics['pairwise_precision']:.3f}, recall "
            f"{metrics['pairwise_recall']:.3f}, F1 "
            f"{metrics['pairwise_f1']:.3f}"
        )
    distribution = result["similarity_scores"]
    lines.append(
        "Similarity scores: "
        f"count={distribution['count']}, min={distribution['min']}, "
        f"max={distribution['max']}, mean={distribution['mean']:.3f}, "
        f"median={distribution['median']:.3f}"
    )
    lines.append(
        "Similarity buckets: "
        + ", ".join(
            f"{bucket}={count}"
            for bucket, count in distribution["buckets"].items()
        )
    )
    if result["error_clusters"]:
        lines.append("False-merge cluster composition:")
        for error in result["error_clusters"]:
            lines.append(
                f"  cluster {error['predicted_cluster_id']} "
                f"({error['size']} articles): "
                + ", ".join(error["expected_story_ids"])
            )
    if result["split_stories"]:
        lines.append("False-split story composition:")
        for error in result["split_stories"]:
            lines.append(
                f"  story {error['expected_story_id']}: clusters "
                + ", ".join(error["predicted_cluster_ids"])
            )
    return "\n".join(lines)
