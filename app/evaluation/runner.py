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
from app.services.cluster_service import DecisionTrace, cluster_articles
from app.services.normalizer import normalize_article_fields
from app.services.settings_service import get_int_setting, set_setting

THRESHOLD_SETTINGS = {
    "default": "fuzzy_threshold_default",
    "en": "fuzzy_threshold_en",
    "fr": "fuzzy_threshold_fr",
    "ru": "fuzzy_threshold_ru",
}

REQUIRED_FIELDS = {
    "article_id",
    "expected_story_id",
    "language",
    "title",
    "summary",
    "canonical_url",
    "published_at",
    "source_id",
    "feed_id",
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


def run_evaluation(
    path: Path,
    threshold: int | None = None,
    setting_overrides: dict[str, int] | None = None,
) -> dict[str, object]:
    records = load_dataset(path)
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        if threshold is not None:
            for setting_key in THRESHOLD_SETTINGS.values():
                set_setting(session, setting_key, str(threshold))
        for key, value in (setting_overrides or {}).items():
            set_setting(session, key, str(value))
        thresholds = {
            name: get_int_setting(session, key, 82)
            for name, key in THRESHOLD_SETTINGS.items()
        }
        sources: dict[str, NewsSource] = {}
        feeds: dict[tuple[str, str], FeedSubscription] = {}
        expected_by_database_id: dict[int, tuple[str, str, str]] = {}
        for record in records:
            source_key = record["source_id"]
            if source_key not in sources:
                source = NewsSource(
                    name=source_key,
                    language=record["language"],
                    display_name=source_key.replace("-", " ").title(),
                    country="benchmark",
                    homepage_url=f"https://{source_key}.benchmark.invalid",
                )
                session.add(source)
                session.flush()
                sources[source_key] = source
            feed_key = (source_key, record["feed_id"])
            if feed_key not in feeds:
                feed = FeedSubscription(
                    source_id=sources[source_key].id,
                    title=record["feed_id"],
                    feed_url=(
                        "https://benchmark.invalid/feeds/"
                        f"{source_key}/{record['feed_id']}"
                    ),
                    category="benchmark",
                    language=record["language"],
                )
                session.add(feed)
                session.flush()
                feeds[feed_key] = feed
            fields = normalize_article_fields(
                record["title"],
                record["summary"],
                record["canonical_url"],
            )
            article = Article(
                source_id=sources[source_key].id,
                feed_id=feeds[feed_key].id,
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
                record.get("scenario", "unspecified"),
            )
        session.commit()
        # SQLite returns timezone-naive values for DateTime columns. Expiring
        # inserted objects keeps all timestamps consistent with queried rows.
        session.expire_all()
        decision_traces: list[DecisionTrace] = []
        cluster_articles(session, decision_traces=decision_traces)
        memberships = session.execute(
            select(ClusterArticle).order_by(ClusterArticle.article_id)
        ).scalars()
        assignments = []
        for membership in memberships:
            article_id, story_id, scenario = expected_by_database_id[
                membership.article_id
            ]
            assignments.append(
                ArticleAssignment(
                    article_id=article_id,
                    expected_story_id=story_id,
                    predicted_cluster_id=membership.cluster_id,
                    language=membership.article.language,
                    similarity_score=membership.similarity_score,
                    match_type=membership.match_type,
                    scenario=scenario,
                )
            )
    engine.dispose()
    result = evaluate_assignments(assignments)
    result["thresholds"] = thresholds
    result["decision_traces"] = [trace.to_dict() for trace in decision_traces]
    return result


def run_threshold_sweep(
    path: Path, thresholds: list[int]
) -> list[dict[str, object]]:
    results = []
    for threshold in thresholds:
        metrics = run_evaluation(path, threshold=threshold)
        results.append({"threshold": threshold, **metrics})
    return results


def format_threshold_sweep(results: list[dict[str, object]]) -> str:
    lines = [
        "Threshold  Precision  Recall  F1     False merges  False splits"
    ]
    for result in results:
        lines.append(
            f"{result['threshold']:<10} "
            f"{result['pairwise_precision']:<10.3f} "
            f"{result['pairwise_recall']:<7.3f} "
            f"{result['pairwise_f1']:<6.3f} "
            f"{result['false_merges']:<13} "
            f"{result['false_splits']}"
        )
    return "\n".join(lines)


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
    lines.append(
        "Match types: "
        + ", ".join(
            f"{match_type}={count}"
            for match_type, count in result["match_types"].items()
        )
    )
    distribution = result["similarity_scores"]
    if distribution["count"]:
        lines.append(
            "Fuzzy-title scores: "
            f"count={distribution['count']}, min={distribution['min']}, "
            f"max={distribution['max']}, "
            f"mean={distribution['mean']:.3f}, "
            f"median={distribution['median']:.3f}"
        )
    else:
        lines.append("Fuzzy-title scores: count=0, no fuzzy assignments")
    lines.append(
        "Fuzzy-title buckets: "
        + ", ".join(
            f"{bucket}={count}"
            for bucket, count in distribution["buckets"].items()
        )
    )
    for scenario, metrics in result.get("by_scenario", {}).items():
        lines.append(
            f"Scenario {scenario}: articles {metrics['articles']}, "
            f"stories {metrics['expected_stories']}, expected pairs "
            f"{metrics['expected_pairs']}, predicted pairs "
            f"{metrics['predicted_pairs']}, false merges "
            f"{metrics['false_merges']}, false splits "
            f"{metrics['false_splits']}; precision "
            f"{metrics['pairwise_precision']:.3f}, recall "
            f"{metrics['pairwise_recall']:.3f}, F1 "
            f"{metrics['pairwise_f1']:.3f}"
        )
        lines.append(
            "  Match types: "
            + ", ".join(
                f"{name}={count}"
                for name, count in metrics["match_types"].items()
            )
        )
        scores = metrics["similarity_scores"]
        lines.append(
            "  Fuzzy score distribution: "
            f"count={scores['count']}, min={scores['min']}, "
            f"max={scores['max']}, mean={scores['mean']}, "
            f"median={scores['median']}, buckets={scores['buckets']}"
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
