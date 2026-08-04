from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Hashable, Iterable
from dataclasses import dataclass
from itertools import combinations
from statistics import mean, median


@dataclass(frozen=True)
class ArticleAssignment:
    article_id: str
    expected_story_id: str
    predicted_cluster_id: Hashable
    language: str
    similarity_score: float | None = None
    match_type: str = "unknown"
    scenario: str = "unspecified"


def format_cluster_key(cluster_id: Hashable) -> str:
    """Return a stable, JSON-compatible cluster identifier."""
    if (
        isinstance(cluster_id, tuple)
        and len(cluster_id) == 2
        and isinstance(cluster_id[0], str)
    ):
        return f"{cluster_id[0]}:{cluster_id[1]}"
    return str(cluster_id)


def _pair_set(
    assignments: Iterable[ArticleAssignment], attribute: str
) -> set[tuple[str, str]]:
    groups: dict[Hashable, list[str]] = defaultdict(list)
    for assignment in assignments:
        groups[getattr(assignment, attribute)].append(assignment.article_id)
    return {
        tuple(sorted(pair))
        for members in groups.values()
        for pair in combinations(members, 2)
    }


def _score(assignments: list[ArticleAssignment]) -> dict[str, float | int]:
    expected_pairs = _pair_set(assignments, "expected_story_id")
    predicted_pairs = _pair_set(assignments, "predicted_cluster_id")
    true_pairs = expected_pairs & predicted_pairs
    precision = (
        len(true_pairs) / len(predicted_pairs) if predicted_pairs else 1.0
    )
    recall = len(true_pairs) / len(expected_pairs) if expected_pairs else 1.0
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision + recall
        else 0.0
    )
    return {
        "pairwise_precision": precision,
        "pairwise_recall": recall,
        "pairwise_f1": f1,
        "expected_pairs": len(expected_pairs),
        "predicted_pairs": len(predicted_pairs),
    }


def _group_metrics(
    assignments: list[ArticleAssignment],
) -> dict[str, object]:
    expected_stories = {
        item.expected_story_id for item in assignments
    }
    match_types = Counter(item.match_type for item in assignments)
    scores = [
        item.similarity_score
        for item in assignments
        if item.similarity_score is not None
        and item.match_type == "fuzzy_title"
    ]
    expected_groups: dict[str, set[Hashable]] = defaultdict(set)
    predicted_groups: dict[Hashable, set[str]] = defaultdict(set)
    for item in assignments:
        expected_groups[item.expected_story_id].add(
            item.predicted_cluster_id
        )
        predicted_groups[item.predicted_cluster_id].add(
            item.expected_story_id
        )
    return {
        "articles": len(assignments),
        "expected_stories": len(expected_stories),
        **_score(assignments),
        "false_merges": sum(
            len(stories) > 1 for stories in predicted_groups.values()
        ),
        "false_splits": sum(
            len(clusters) > 1 for clusters in expected_groups.values()
        ),
        "match_types": dict(sorted(match_types.items())),
        "similarity_scores": _score_distribution(scores),
    }


def evaluate_assignments(
    assignments: Iterable[ArticleAssignment],
) -> dict[str, object]:
    items = list(assignments)
    article_ids = [item.article_id for item in items]
    if len(article_ids) != len(set(article_ids)):
        raise ValueError("article_id values must be unique")

    expected_to_predicted: dict[str, set[Hashable]] = defaultdict(set)
    predicted_to_expected: dict[Hashable, set[str]] = defaultdict(set)
    predicted_members: dict[Hashable, list[str]] = defaultdict(list)
    for item in items:
        expected_to_predicted[item.expected_story_id].add(
            item.predicted_cluster_id
        )
        predicted_to_expected[item.predicted_cluster_id].add(
            item.expected_story_id
        )
        predicted_members[item.predicted_cluster_id].append(item.article_id)

    false_merge_ids = {
        cluster_id
        for cluster_id, stories in predicted_to_expected.items()
        if len(stories) > 1
    }
    false_split_ids = {
        story_id
        for story_id, clusters in expected_to_predicted.items()
        if len(clusters) > 1
    }
    assignments_by_match_type = {
        match_type: [item for item in items if item.match_type == match_type]
        for match_type in sorted({item.match_type for item in items})
    }
    score_distributions = {
        match_type: _score_distribution(
            [
                item.similarity_score
                for item in matches
                if item.similarity_score is not None
            ]
        )
        for match_type, matches in assignments_by_match_type.items()
    }
    result: dict[str, object] = {
        "articles": len(items),
        "expected_stories": len(expected_to_predicted),
        "predicted_clusters": len(predicted_to_expected),
        **_score(items),
        "false_merges": len(false_merge_ids),
        "false_splits": len(false_split_ids),
        "false_merge_rate": (
            len(false_merge_ids) / len(predicted_to_expected)
            if predicted_to_expected
            else 0.0
        ),
        "by_language": {
            language: _score(
                [item for item in items if item.language == language]
            )
            for language in sorted({item.language for item in items})
        },
        "by_scenario": {
            scenario: _group_metrics(
                [item for item in items if item.scenario == scenario]
            )
            for scenario in sorted({item.scenario for item in items})
        },
        "match_types": {
            match_type: len(matches)
            for match_type, matches in assignments_by_match_type.items()
        },
        "similarity_scores": score_distributions.get(
            "fuzzy_title", _score_distribution([])
        ),
        "score_distributions": score_distributions,
        "error_clusters": [
            {
                "predicted_cluster_id": format_cluster_key(cluster_id),
                "size": len(predicted_members[cluster_id]),
                "article_ids": sorted(predicted_members[cluster_id]),
                "expected_story_ids": sorted(
                    predicted_to_expected[cluster_id]
                ),
            }
            for cluster_id in sorted(false_merge_ids, key=str)
        ],
        "split_stories": [
            {
                "expected_story_id": story_id,
                "predicted_cluster_ids": sorted(
                    map(format_cluster_key, expected_to_predicted[story_id])
                ),
            }
            for story_id in sorted(false_split_ids)
        ],
    }
    return result


def _score_distribution(scores: list[float]) -> dict[str, object]:
    buckets = Counter(
        "100"
        if score == 100
        else f"{int(score // 10) * 10}-{int(score // 10) * 10 + 9}"
        for score in scores
    )
    return {
        "count": len(scores),
        "min": min(scores) if scores else None,
        "max": max(scores) if scores else None,
        "mean": mean(scores) if scores else None,
        "median": median(scores) if scores else None,
        "buckets": dict(sorted(buckets.items())),
    }
