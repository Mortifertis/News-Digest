import json

import pytest

from app.evaluation.clustering_metrics import (
    ArticleAssignment,
    evaluate_assignments,
)
from app.evaluation.runner import load_dataset


def assignment(
    article_id: str,
    expected: str,
    predicted: str,
    language: str = "en",
    score: float = 90.0,
) -> ArticleAssignment:
    return ArticleAssignment(
        article_id,
        expected,
        predicted,
        language,
        score,
    )


def test_pairwise_metrics_and_errors() -> None:
    result = evaluate_assignments(
        [
            assignment("a", "one", "x"),
            assignment("b", "one", "x"),
            assignment("c", "two", "x"),
            assignment("d", "two", "y"),
        ]
    )

    assert result["pairwise_precision"] == pytest.approx(1 / 3)
    assert result["pairwise_recall"] == pytest.approx(1 / 2)
    assert result["pairwise_f1"] == pytest.approx(0.4)
    assert result["false_merges"] == 1
    assert result["false_splits"] == 1
    assert result["false_merge_rate"] == pytest.approx(0.5)
    assert result["error_clusters"] == [
        {
            "predicted_cluster_id": "x",
            "size": 3,
            "article_ids": ["a", "b", "c"],
            "expected_story_ids": ["one", "two"],
        }
    ]


def test_metrics_are_broken_down_by_language() -> None:
    result = evaluate_assignments(
        [
            assignment("en-1", "en-story", "one", "en"),
            assignment("en-2", "en-story", "one", "en"),
            assignment("fr-1", "fr-story", "two", "fr"),
            assignment("fr-2", "fr-story", "three", "fr"),
        ]
    )

    assert result["by_language"]["en"]["pairwise_recall"] == 1.0
    assert result["by_language"]["fr"]["pairwise_recall"] == 0.0
    assert result["similarity_scores"]["count"] == 4


def test_duplicate_article_ids_are_rejected() -> None:
    with pytest.raises(ValueError, match="article_id values must be unique"):
        evaluate_assignments(
            [
                assignment("same", "one", "x"),
                assignment("same", "two", "y"),
            ]
        )


def test_dataset_loader_reports_missing_fields(tmp_path) -> None:
    path = tmp_path / "invalid.jsonl"
    path.write_text(json.dumps({"article_id": "a"}) + "\n")

    with pytest.raises(ValueError, match="missing fields"):
        load_dataset(path)
