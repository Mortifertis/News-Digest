from pathlib import Path

from app.evaluation.runner import run_evaluation

FIXTURE = Path("tests/fixtures/clustering_paraphrase_evidence.jsonl")


def trace_by_article(result):
    return {trace["article_id"]: trace for trace in result["decision_traces"]}


def test_paraphrase_fixture_accepts_authoritative_pairs() -> None:
    result = run_evaluation(FIXTURE, case_scope="isolated")
    traces = trace_by_article(result)

    museum = traces["en-museum-b"]
    assert museum["match_type"] == "paraphrase"
    assert museum["decision_reason"] == "paraphrase_accepted"
    assert museum["paraphrase_evidence"]["acceptance_mode"] == "anchor_rich"

    french = traces["fr-metro-b"]
    evidence = french["paraphrase_evidence"]
    assert french["match_type"] == "paraphrase"
    assert evidence["acceptance_mode"] == "concept_supported"
    assert evidence["shared_domains"] == ("rail_transit",)
    assert evidence["shared_events"] == ("service_opening",)
    assert "rivenord" in evidence["distinctive_anchors"]

    russian = traces["ru-metro-b"]
    evidence = russian["paraphrase_evidence"]
    assert russian["match_type"] == "paraphrase"
    assert evidence["acceptance_mode"] == "concept_supported"
    assert "северном" in evidence["distinctive_anchors"]


def test_paraphrase_fixture_rejects_different_city() -> None:
    result = run_evaluation(FIXTURE, case_scope="isolated")
    traces = trace_by_article(result)
    assert traces["fr-city-b"]["match_type"] == "new_cluster"
    evidence = traces["fr-city-b"]["paraphrase_evidence"]
    assert evidence["outcome"] == "rejected"
    assert "no_distinctive_anchor" in evidence["rejection_reasons"]


def test_paraphrase_search_chooses_lower_scored_supported_candidate() -> None:
    result = run_evaluation(FIXTURE, case_scope="isolated")
    traces = trace_by_article(result)
    trace = traces["en-multi-input"]

    assert trace["match_type"] == "paraphrase"
    assert trace["candidate_article_id"] == "en-multi-b"
    assert trace["paraphrase_evidence"]["acceptance_mode"] == (
        "concept_supported"
    )
