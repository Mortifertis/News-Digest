from copy import deepcopy
from pathlib import Path

from app.evaluation.quality_gate import (
    ADVERSARIAL_DEV_PROFILE,
    SMOKE_PROFILE,
    check_clustering_quality,
)
from app.evaluation.runner import run_evaluation


def smoke_report():
    return {
        "case_scope_resolved": "global",
        "pairwise_precision": 1.0,
        "pairwise_recall": 1.0,
        "pairwise_f1": 1.0,
        "false_merges": 0,
        "false_splits": 0,
        "by_scenario": {
            "near_duplicate_smoke": {
                "pairwise_precision": 1.0,
                "pairwise_recall": 1.0,
                "pairwise_f1": 1.0,
                "false_merges": 0,
                "false_splits": 0,
            },
        },
    }


def adversarial_report():
    return run_evaluation(
        Path("benchmarks/clustering_adversarial_dev.jsonl"),
        case_scope="isolated",
    )


def test_smoke_profile_passes_correct_report():
    result = check_clustering_quality(smoke_report(), SMOKE_PROFILE)

    assert result.passed
    assert result.violations == ()


def test_adversarial_profile_passes_current_baseline():
    result = check_clustering_quality(
        adversarial_report(), ADVERSARIAL_DEV_PROFILE
    )

    assert result.passed


def test_global_regressions_fail():
    report = adversarial_report()
    report.update({
        "pairwise_precision": 0.99,
        "pairwise_recall": 0.20,
        "false_merges": 1,
        "false_splits": 24,
    })

    result = check_clustering_quality(report, ADVERSARIAL_DEV_PROFILE)

    assert not result.passed
    assert [item.metric_path for item in result.violations[:4]] == [
        "pairwise_precision",
        "pairwise_recall",
        "false_merges",
        "false_splits",
    ]


def test_short_text_regression_and_missing_scenario_fail():
    report = adversarial_report()
    report = deepcopy(report)
    report["by_scenario"]["short_text"]["false_splits"] = 1
    report["by_scenario"].pop("reused_live_url")

    result = check_clustering_quality(report, ADVERSARIAL_DEV_PROFILE)

    assert not result.passed
    paths = [item.metric_path for item in result.violations]
    assert "scenarios.short_text.false_splits" in paths
    assert "scenarios.reused_live_url" in paths


def test_wrong_case_scope_fails():
    report = adversarial_report()
    report["case_scope_resolved"] = "global"

    result = check_clustering_quality(report, ADVERSARIAL_DEV_PROFILE)

    assert not result.passed
    assert result.violations[0].metric_path == "case_scope_resolved"


def test_improved_recall_and_false_splits_passes():
    report = adversarial_report()
    report["pairwise_recall"] = 0.9
    report["pairwise_f1"] = 0.95
    report["false_splits"] = 1

    result = check_clustering_quality(report, ADVERSARIAL_DEV_PROFILE)

    assert result.passed
