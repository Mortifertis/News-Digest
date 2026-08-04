import pytest

from app.services.action_evidence import (
    ActionEvidenceSource,
    ActionFamily,
    ActionState,
    extract_action_profile,
)


@pytest.mark.parametrize(
    ("language", "appointed", "removed"),
    (
        (
            "en",
            "President names Elena Ward as transport minister",
            "President dismisses transport minister Elena Ward",
        ),
        (
            "fr",
            "Le président nomme Claire Martin ministre",
            "Le président limoge la ministre Claire Martin",
        ),
        (
            "ru",
            "Президент назначил Анну Орлову министром",
            "Президент уволил министра Анну Орлову",
        ),
    ),
)
def test_extracts_multilingual_personnel_polarity(
    language, appointed, removed
):
    first = extract_action_profile(appointed, "", language)
    second = extract_action_profile(removed, "", language)

    assert first.resolved_states[0].state is ActionState.APPOINTED
    assert second.resolved_states[0].state is ActionState.REMOVED


@pytest.mark.parametrize(
    "title",
    (
        "Storm named Aurora",
        "Report names the minister in an investigation",
        "The company removed old equipment",
        "Infection rate rises",
        "Crime rate falls",
        "Approval rate remains unchanged",
    ),
)
def test_avoids_obvious_false_positives(title):
    assert not extract_action_profile(title, "", "en").resolved_states


@pytest.mark.parametrize(
    ("language", "approved", "rejected"),
    (
        ("en", "Council approves plan", "Council rejects plan"),
        ("fr", "Conseil approuve le plan", "Conseil rejette le plan"),
        ("ru", "Совет одобрил план", "Совет отклонил план"),
    ),
)
def test_extracts_decision_outcomes(language, approved, rejected):
    assert extract_action_profile(
        approved, "", language
    ).resolved_states[0].state is ActionState.APPROVED
    assert extract_action_profile(
        rejected, "", language
    ).resolved_states[0].state is ActionState.REJECTED


def test_ambiguous_title_is_not_resolved():
    profile = extract_action_profile(
        "Minister appointed after predecessor dismissed", "", "en"
    )

    assert profile.resolved_states == ()
    assert profile.ambiguous_families == (ActionFamily.PERSONNEL_ROLE,)


def test_title_precedes_summary_and_extraction_is_deterministic():
    arguments = (
        "President dismisses transport minister",
        "She was appointed as minister last year",
        "en",
    )

    first = extract_action_profile(*arguments)
    assert first == extract_action_profile(*arguments)
    assert first.resolved_states[0].state is ActionState.REMOVED
    assert first.resolved_states[0].source is ActionEvidenceSource.TITLE


def test_summary_is_used_when_title_has_no_action():
    profile = extract_action_profile(
        "Elena Ward becomes transport minister",
        "The president appointed her as minister",
        "en",
    )

    assert profile.resolved_states[0].state is ActionState.APPOINTED
    assert profile.resolved_states[0].source is ActionEvidenceSource.SUMMARY
