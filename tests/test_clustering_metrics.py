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
    match_type: str = "fuzzy_title",
    scenario: str = "unspecified",
) -> ArticleAssignment:
    return ArticleAssignment(
        article_id,
        expected,
        predicted,
        language,
        score,
        match_type,
        scenario,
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
    assert result["match_types"] == {"fuzzy_title": 4}


def test_metrics_are_broken_down_by_scenario() -> None:
    items = [
        assignment("a", "one", "x", scenario="short_text"),
        assignment("b", "one", "y", scenario="short_text"),
    ]

    assert evaluate_assignments(items)["by_scenario"]["short_text"][
        "pairwise_recall"
    ] == 0.0


def test_score_distributions_separate_exact_and_fuzzy_matches() -> None:
    result = evaluate_assignments(
        [
            assignment("a", "one", "x", score=100, match_type="new_cluster"),
            assignment("b", "one", "x", score=100, match_type="exact_url"),
            assignment("c", "one", "x", score=87, match_type="fuzzy_title"),
        ]
    )

    assert result["match_types"] == {
        "exact_url": 1,
        "fuzzy_title": 1,
        "new_cluster": 1,
    }
    assert result["similarity_scores"]["count"] == 1
    assert result["similarity_scores"]["mean"] == 87
    assert result["score_distributions"]["exact_url"]["mean"] == 100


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
