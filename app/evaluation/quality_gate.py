"""Typed quality gates for clustering evaluation reports."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from enum import StrEnum


class QualityGateProfileName(StrEnum):
    SMOKE = "smoke"
    ADVERSARIAL_DEV = "adversarial-dev"


@dataclass(frozen=True)
class ScenarioQualityConstraint:
    scenario: str
    min_precision: float | None = None
    min_recall: float | None = None
    min_f1: float | None = None
    max_false_merges: int | None = None
    max_false_splits: int | None = None


@dataclass(frozen=True)
class ClusteringQualityProfile:
    name: QualityGateProfileName
    required_case_scope: str
    min_precision: float
    min_recall: float
    min_f1: float
    max_false_merges: int
    max_false_splits: int
    scenarios: tuple[ScenarioQualityConstraint, ...]


@dataclass(frozen=True)
class QualityGateViolation:
    metric_path: str
    comparator: str
    expected: float | int | str
    actual: float | int | str | None


@dataclass(frozen=True)
class QualityGateResult:
    profile: str
    passed: bool
    violations: tuple[QualityGateViolation, ...]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


SMOKE_PROFILE = ClusteringQualityProfile(
    name=QualityGateProfileName.SMOKE,
    required_case_scope="global",
    min_precision=1.0,
    min_recall=1.0,
    min_f1=1.0,
    max_false_merges=0,
    max_false_splits=0,
    scenarios=(
        ScenarioQualityConstraint(
            "near_duplicate_smoke",
            min_precision=1.0,
            min_recall=1.0,
            min_f1=1.0,
            max_false_merges=0,
            max_false_splits=0,
        ),
    ),
)

ADVERSARIAL_DEV_PROFILE = ClusteringQualityProfile(
    name=QualityGateProfileName.ADVERSARIAL_DEV,
    required_case_scope="isolated",
    min_precision=1.0,
    min_recall=0.333,
    min_f1=0.5,
    max_false_merges=0,
    max_false_splits=20,
    scenarios=(
        ScenarioQualityConstraint(
            "short_text",
            min_precision=1.0,
            min_recall=1.0,
            min_f1=1.0,
            max_false_merges=0,
            max_false_splits=0,
        ),
        ScenarioQualityConstraint(
            "reused_live_url",
            min_precision=1.0,
            min_recall=1.0,
            min_f1=1.0,
            max_false_merges=0,
            max_false_splits=0,
        ),
        ScenarioQualityConstraint("recurring_report", max_false_merges=0),
        ScenarioQualityConstraint("time_boundary", max_false_merges=0),
        ScenarioQualityConstraint(
            "same_entity_different_event", max_false_merges=0
        ),
        ScenarioQualityConstraint(
            "same_event_paraphrase",
            min_precision=1.0,
            min_recall=1.0,
            min_f1=1.0,
            max_false_merges=0,
            max_false_splits=0,
        ),
    ),
)

QUALITY_PROFILES = {
    QualityGateProfileName.SMOKE: SMOKE_PROFILE,
    QualityGateProfileName.ADVERSARIAL_DEV: ADVERSARIAL_DEV_PROFILE,
}


def get_quality_profile(name: str) -> ClusteringQualityProfile:
    return QUALITY_PROFILES[QualityGateProfileName(name)]


def check_clustering_quality(
    report: Mapping[str, object],
    profile: ClusteringQualityProfile,
) -> QualityGateResult:
    violations: list[QualityGateViolation] = []
    _check_equal(
        violations,
        "case_scope_resolved",
        profile.required_case_scope,
        report.get("case_scope_resolved"),
    )
    _check_min(violations, "pairwise_precision", profile.min_precision, report)
    _check_min(violations, "pairwise_recall", profile.min_recall, report)
    _check_min(violations, "pairwise_f1", profile.min_f1, report)
    _check_max(violations, "false_merges", profile.max_false_merges, report)
    _check_max(violations, "false_splits", profile.max_false_splits, report)

    scenarios = report.get("by_scenario", {})
    if not isinstance(scenarios, Mapping):
        scenarios = {}
    for constraint in profile.scenarios:
        prefix = f"scenarios.{constraint.scenario}"
        metrics = scenarios.get(constraint.scenario)
        if not isinstance(metrics, Mapping):
            violations.append(QualityGateViolation(
                prefix,
                "present",
                "present",
                None,
            ))
            continue
        _check_optional_min(
            violations,
            f"{prefix}.pairwise_precision",
            constraint.min_precision,
            metrics.get("pairwise_precision"),
        )
        _check_optional_min(
            violations,
            f"{prefix}.pairwise_recall",
            constraint.min_recall,
            metrics.get("pairwise_recall"),
        )
        _check_optional_min(
            violations,
            f"{prefix}.pairwise_f1",
            constraint.min_f1,
            metrics.get("pairwise_f1"),
        )
        _check_optional_max(
            violations,
            f"{prefix}.false_merges",
            constraint.max_false_merges,
            metrics.get("false_merges"),
        )
        _check_optional_max(
            violations,
            f"{prefix}.false_splits",
            constraint.max_false_splits,
            metrics.get("false_splits"),
        )
    return QualityGateResult(
        profile=profile.name.value,
        passed=not violations,
        violations=tuple(violations),
    )


def _check_equal(
    violations: list[QualityGateViolation],
    path: str,
    expected: str,
    actual: object,
) -> None:
    if actual != expected:
        violations.append(QualityGateViolation(path, "==", expected, actual))


def _check_min(
    violations: list[QualityGateViolation],
    path: str,
    expected: float,
    report: Mapping[str, object],
) -> None:
    _check_optional_min(violations, path, expected, report.get(path))


def _check_max(
    violations: list[QualityGateViolation],
    path: str,
    expected: int,
    report: Mapping[str, object],
) -> None:
    _check_optional_max(violations, path, expected, report.get(path))


def _check_optional_min(
    violations: list[QualityGateViolation],
    path: str,
    expected: float | None,
    actual: object,
) -> None:
    if expected is None:
        return
    if not isinstance(actual, int | float) or actual < expected:
        violations.append(QualityGateViolation(path, ">=", expected, actual))


def _check_optional_max(
    violations: list[QualityGateViolation],
    path: str,
    expected: int | None,
    actual: object,
) -> None:
    if expected is None:
        return
    if not isinstance(actual, int) or actual > expected:
        violations.append(QualityGateViolation(path, "<=", expected, actual))
