from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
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
    format_cluster_key,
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


class EvaluationCaseScope(StrEnum):
    AUTO = "auto"
    GLOBAL = "global"
    ISOLATED = "isolated"


@dataclass(frozen=True)
class EvaluationGroupResult:
    assignments: tuple[ArticleAssignment, ...]
    decision_traces: tuple[dict[str, object], ...]
    thresholds: dict[str, int]


def load_dataset(path: Path) -> list[dict[str, str]]:
    records: list[dict[str, str]] = []
    seen_article_ids: set[str] = set()
    case_presence: list[bool] = []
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
            article_id = record["article_id"]
            if article_id in seen_article_ids:
                raise ValueError(f"duplicate article_id: {article_id}")
            seen_article_ids.add(article_id)
            has_case = "case_id" in record
            case_presence.append(has_case)
            if has_case:
                case_id = record["case_id"]
                if not isinstance(case_id, str) or not case_id.strip():
                    raise ValueError(
                        f"line {line_number}: case_id must be a "
                        "non-empty string"
                    )
                record["case_id"] = case_id.strip()
            records.append(record)
    if not records:
        raise ValueError("dataset must contain at least one article")
    if any(case_presence) and not all(case_presence):
        raise ValueError("case_id must be present on every record or none")
    if all(case_presence):
        story_cases: dict[str, str] = {}
        for record in records:
            story_id = record["expected_story_id"]
            case_id = record["case_id"]
            previous = story_cases.setdefault(story_id, case_id)
            if previous != case_id:
                raise ValueError(
                    "expected_story_id must not occur in multiple case_id "
                    f"values: {story_id}"
                )
    return records


def _resolve_scope(
    records: list[dict[str, str]], requested: EvaluationCaseScope
) -> EvaluationCaseScope:
    has_cases = "case_id" in records[0]
    if requested is EvaluationCaseScope.ISOLATED and not has_cases:
        raise ValueError(
            "isolated case scope requires case_id on every record"
        )
    if requested is EvaluationCaseScope.AUTO:
        return (
            EvaluationCaseScope.ISOLATED
            if has_cases
            else EvaluationCaseScope.GLOBAL
        )
    return requested


def _json_compatible(value: object) -> object:
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, tuple):
        return tuple(_json_compatible(item) for item in value)
    if isinstance(value, list):
        return [_json_compatible(item) for item in value]
    if isinstance(value, dict):
        return {
            str(key): _json_compatible(item)
            for key, item in value.items()
        }
    return value


def _add_candidate_keys(
    trace: dict[str, object], group_key: str
) -> dict[str, object]:
    def add_key(container: dict[str, object]) -> None:
        candidate_id = container.get("candidate_cluster_id")
        if candidate_id is not None:
            key = (group_key, candidate_id) if group_key else candidate_id
            container["candidate_cluster_key"] = format_cluster_key(key)

    add_key(trace)
    for name in (
        "reusable_url_guard",
        "short_text_evidence",
        "fuzzy_marker_evidence",
        "paraphrase_evidence",
    ):
        nested = trace.get(name)
        if isinstance(nested, dict):
            add_key(nested)
    return trace


def _run_record_group(
    records: list[dict[str, str]],
    *,
    group_key: str,
    threshold: int | None,
    setting_overrides: dict[str, int] | None,
    original_positions: dict[str, int],
) -> EvaluationGroupResult:
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    try:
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
            expected: dict[int, tuple[str, str, str]] = {}
            for record in records:
                source_key = record["source_id"]
                if source_key not in sources:
                    source = NewsSource(
                        name=source_key,
                        language=record["language"],
                        display_name=source_key.replace("-", " ").title(),
                        country="benchmark",
                        homepage_url=(
                            f"https://{source_key}.benchmark.invalid"
                        ),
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
                expected[article.id] = (
                    record["article_id"],
                    record["expected_story_id"],
                    record.get("scenario", "unspecified"),
                )
            session.commit()
            session.expire_all()
            raw_traces: list[DecisionTrace] = []
            cluster_articles(session, decision_traces=raw_traces)
            memberships = session.execute(
                select(ClusterArticle).order_by(ClusterArticle.article_id)
            ).scalars()
            assignments = []
            for membership in memberships:
                article_id, story_id, scenario = expected[
                    membership.article_id
                ]
                cluster_id = (
                    (group_key, membership.cluster_id)
                    if group_key
                    else membership.cluster_id
                )
                assignments.append(
                    ArticleAssignment(
                        article_id=article_id,
                        expected_story_id=story_id,
                        predicted_cluster_id=cluster_id,
                        language=membership.article.language,
                        similarity_score=membership.similarity_score,
                        match_type=membership.match_type,
                        scenario=scenario,
                    )
                )
            traces = []
            cases_by_article = {
                record["article_id"]: record.get("case_id")
                for record in records
            }
            for raw_trace in raw_traces:
                trace = _add_candidate_keys(
                    _json_compatible(raw_trace.to_dict()), group_key
                )
                trace["evaluation_case_id"] = cases_by_article[
                    raw_trace.article_id
                ]
                trace["evaluation_cluster_scope"] = (
                    EvaluationCaseScope.ISOLATED.value
                    if group_key
                    else EvaluationCaseScope.GLOBAL.value
                )
                trace["evaluation_record_index"] = original_positions[
                    raw_trace.article_id
                ]
                traces.append(trace)
        return EvaluationGroupResult(
            assignments=tuple(assignments),
            decision_traces=tuple(traces),
            thresholds=thresholds,
        )
    finally:
        engine.dispose()


def run_evaluation(
    path: Path,
    threshold: int | None = None,
    setting_overrides: dict[str, int] | None = None,
    case_scope: EvaluationCaseScope | str = EvaluationCaseScope.AUTO,
) -> dict[str, object]:
    records = load_dataset(path)
    try:
        requested = EvaluationCaseScope(case_scope)
    except ValueError as exc:
        choices = ", ".join(scope.value for scope in EvaluationCaseScope)
        raise ValueError(f"case_scope must be one of: {choices}") from exc
    resolved = _resolve_scope(records, requested)
    positions = {
        record["article_id"]: index for index, record in enumerate(records)
    }
    if resolved is EvaluationCaseScope.ISOLATED:
        grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
        for record in records:
            grouped[record["case_id"]].append(record)
        groups = list(grouped.items())
    else:
        groups = [("", records)]

    assignments: list[ArticleAssignment] = []
    traces: list[dict[str, object]] = []
    effective_thresholds: dict[str, int] | None = None
    for group_key, group_records in groups:
        group_result = _run_record_group(
            group_records,
            group_key=group_key,
            threshold=threshold,
            setting_overrides=setting_overrides,
            original_positions=positions,
        )
        if (
            effective_thresholds is not None
            and group_result.thresholds != effective_thresholds
        ):
            raise RuntimeError("effective thresholds differ between cases")
        effective_thresholds = group_result.thresholds
        assignments.extend(group_result.assignments)
        traces.extend(group_result.decision_traces)

    result = evaluate_assignments(assignments)
    result["thresholds"] = effective_thresholds or {}
    result["decision_traces"] = sorted(
        traces, key=lambda trace: trace["evaluation_record_index"]
    )
    result["case_scope_requested"] = requested.value
    result["case_scope_resolved"] = resolved.value
    result["case_count"] = (
        len({record["case_id"] for record in records})
        if "case_id" in records[0]
        else 1
    )
    return result


def run_threshold_sweep(
    path: Path,
    thresholds: list[int],
    case_scope: EvaluationCaseScope | str = EvaluationCaseScope.AUTO,
) -> list[dict[str, object]]:
    return [
        {
            "threshold": threshold,
            **run_evaluation(
                path, threshold=threshold, case_scope=case_scope
            ),
        }
        for threshold in thresholds
    ]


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
        f"Evaluation scope: {result.get('case_scope_resolved', 'global')}",
        f"Cases: {result.get('case_count', 1)}",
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
            f"{kind}={count}"
            for kind, count in result["match_types"].items()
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
