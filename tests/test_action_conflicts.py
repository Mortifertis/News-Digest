import json
from dataclasses import is_dataclass
from enum import Enum
from pathlib import Path

from sqlalchemy.orm import DeclarativeBase

from app.evaluation.quality_gate import (
    ADVERSARIAL_DEV_PROFILE,
    QUALITY_PROFILES,
    check_clustering_quality,
)
from app.evaluation.runner import run_evaluation

FIXTURE_PATH = Path("tests/fixtures/clustering_action_conflicts.jsonl")


def _fixture_result():
    return run_evaluation(FIXTURE_PATH, case_scope="isolated")


def _trace_by_id(result, article_id):
    for trace in result["decision_traces"]:
        if trace["article_id"] == article_id:
            return trace
    raise AssertionError(article_id)


def _assert_json_compatible(value):
    assert not isinstance(value, DeclarativeBase)
    assert not isinstance(value, Enum)
    assert not is_dataclass(value)
    assert not isinstance(value, set)
    if isinstance(value, dict):
        assert all(isinstance(key, str) for key in value)
        for item in value.values():
            _assert_json_compatible(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _assert_json_compatible(item)


def test_jsonl_action_fixture_is_deterministic_and_isolated():
    first = _fixture_result()
    second = _fixture_result()
    records = [
        json.loads(line)
        for line in FIXTURE_PATH.read_text(encoding="utf-8").splitlines()
    ]

    assert first == second
    assert first["case_scope_resolved"] == "isolated"
    assert first["case_count"] == len({item["case_id"] for item in records})
    assert first["false_merges"] == 0
    assert first["false_splits"] == 0
    assert len(first["decision_traces"]) == len(records)
    assert [trace["article_id"] for trace in first["decision_traces"]] == [
        record["article_id"] for record in records
    ]
    assert [
        trace["evaluation_record_index"]
        for trace in first["decision_traces"]
    ] == list(range(len(records)))
    assert [
        trace["evaluation_case_id"] for trace in first["decision_traces"]
    ] == [record["case_id"] for record in records]
    _assert_json_compatible(first)


def test_long_personnel_action_conflicts_keep_rejected_provenance():
    result = _fixture_result()

    for article_id, family in (
        ("apc2", "personnel_role"),
        ("fpc2", "personnel_role"),
        ("rpc2", "personnel_role"),
    ):
        trace = _trace_by_id(result, article_id)
        evidence = trace["fuzzy_marker_evidence"]
        assert trace["decision_reason"] == "fuzzy_action_conflict"
        assert trace["candidate_article_id"] is None
        assert trace["candidate_cluster_id"] is None
        assert evidence["outcome"] == "conflict"
        assert list(evidence["rejection_reasons"]) == ["action_conflict"]
        assert evidence["action_evidence"]["conflicts"]
        assert evidence["action_evidence"]["conflicts"][0].startswith(family)


def test_same_state_fuzzy_contract_does_not_use_action_as_acceptance():
    result = _fixture_result()
    trace = _trace_by_id(result, "eps2")
    evidence = trace["fuzzy_marker_evidence"]

    assert trace["match_type"] == "fuzzy_title"
    assert trace["decision_reason"] == "fuzzy_accepted"
    assert evidence["outcome"] == "compatible"
    assert list(evidence["rejection_reasons"]) == []
    assert list(evidence["action_evidence"]["conflicts"]) == []
    assert list(evidence["action_evidence"]["shared_states"]) == [
        "personnel_role:appointed"
    ]


def test_decision_policy_short_and_mixed_conflicts():
    result = _fixture_result()

    decision = _trace_by_id(result, "edc2")
    assert decision["decision_reason"] == "fuzzy_action_conflict"
    assert sorted(
        decision["fuzzy_marker_evidence"]["action_evidence"]["conflicts"]
    ) == ["decision_outcome:rejected->approved"]

    policy = _trace_by_id(result, "epr2")
    assert policy["decision_reason"] == "fuzzy_action_conflict"
    assert (
        policy["fuzzy_marker_evidence"]["conflicting_marker_categories"]
        == ()
    )
    assert policy["fuzzy_marker_evidence"]["action_evidence"]["conflicts"]

    short = _trace_by_id(result, "esac2")
    assert short["decision_reason"] == "short_text_action_conflict"
    assert short["candidate_article_id"] is None
    short_evidence = short["short_text_evidence"]
    assert short_evidence["outcome"] == "rejected"
    assert short_evidence["acceptance_mode"] is None
    assert short_evidence["effective_threshold"] is None
    assert "action_conflict" in short_evidence["rejection_reasons"]

    mixed = _trace_by_id(result, "emec2")
    assert mixed["decision_reason"] == "fuzzy_evidence_conflict"
    assert list(mixed["fuzzy_marker_evidence"]["rejection_reasons"]) == [
        "marker_conflict",
        "action_conflict",
    ]


def test_reusable_conflict_falls_back_without_provenance_mixing():
    result = _fixture_result()
    trace = _trace_by_id(result, "eraf3")
    guard = trace["reusable_url_guard"]

    assert guard["outcome"] == "rejected"
    assert guard["candidate_article_id"] == "eraf1"
    assert guard["candidate_cluster_key"] == "en-reusable-action-fallback:1"
    assert list(guard["rejection_reasons"]) == ["action_conflict"]
    assert guard["action_evidence"]["conflicts"]
    assert trace["decision_reason"] == "fuzzy_accepted"
    assert trace["candidate_article_id"] == "eraf2"
    assert trace["candidate_cluster_key"] == "en-reusable-action-fallback:2"


def test_fuzzy_fallback_and_ambiguous_action_contracts():
    result = _fixture_result()
    fallback = _trace_by_id(result, "efaf3")
    ambiguous = _trace_by_id(result, "eaa2")

    assert fallback["decision_reason"] == "fuzzy_accepted"
    assert fallback["candidate_article_id"] == "efaf2"
    assert list(
        fallback["fuzzy_marker_evidence"]["action_evidence"][
            "shared_states"
        ]
    ) == ["personnel_role:appointed"]

    action_evidence = ambiguous["fuzzy_marker_evidence"]["action_evidence"]
    assert ambiguous["decision_reason"] == "fuzzy_accepted"
    assert list(action_evidence["candidate_ambiguous_families"]) == [
        "personnel_role"
    ]
    assert list(action_evidence["conflicts"]) == []


def test_adversarial_dev_quality_gate_still_passes():
    report = run_evaluation(
        Path("benchmarks/clustering_adversarial_dev.jsonl"),
        case_scope="isolated",
    )
    gate = check_clustering_quality(report, ADVERSARIAL_DEV_PROFILE)

    assert gate.passed, gate.violations
    assert "tests/fixtures/clustering_action_conflicts.jsonl" not in {
        str(profile.name) for profile in QUALITY_PROFILES.values()
    }
