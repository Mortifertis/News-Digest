import pytest

from app.services.action_evidence import (
    ActionEvidenceSource,
    ActionFamily,
    ActionState,
    extract_action_profile,
    validate_action_configuration,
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



def test_action_configuration_is_valid():
    validate_action_configuration()


def test_french_nomination_and_rate_patterns():
    nomination = extract_action_profile(
        "Le conseil annonce la nomination de Claire Martin comme ministre",
        "",
        "fr",
    )
    raises = extract_action_profile(
        "La banque centrale relève son taux directeur",
        "",
        "fr",
    )
    raised = extract_action_profile(
        "Le taux directeur a été relevé",
        "",
        "fr",
    )

    assert nomination.resolved_states[0].state is ActionState.APPOINTED
    assert raises.resolved_states[0].state is ActionState.RAISED
    assert raised.resolved_states[0].state is ActionState.RAISED


def test_russian_approval_active_and_passive_patterns():
    active = extract_action_profile("Совет утвердил план", "", "ru")
    passive = extract_action_profile("План утверждён советом", "", "ru")

    assert active.resolved_states[0].state is ActionState.APPROVED
    assert passive.resolved_states[0].state is ActionState.APPROVED


@pytest.mark.parametrize(
    ("title", "language"),
    (
        ("Le taux d’infection augmente", "fr"),
        ("Уровень преступности снизился", "ru"),
    ),
)
def test_avoids_multilingual_policy_false_positives(title, language):
    assert not extract_action_profile(title, "", language).resolved_states


def test_action_states_by_family_is_immutable():
    from app.services.action_evidence import ACTION_STATES_BY_FAMILY

    with pytest.raises(TypeError):
        ACTION_STATES_BY_FAMILY[ActionFamily.PERSONNEL_ROLE] = frozenset()

    assert isinstance(
        ACTION_STATES_BY_FAMILY[ActionFamily.PERSONNEL_ROLE], frozenset
    )


def _copy_actions(actions):
    return {
        language: {
            family: {
                state: tuple(patterns)
                for state, patterns in states.items()
            }
            for family, states in families.items()
        }
        for language, families in actions.items()
    }


def _copy_contexts(contexts):
    return {
        language: {
            family: tuple(values)
            for family, values in families.items()
        }
        for language, families in contexts.items()
    }


@pytest.mark.parametrize(
    "mutate",
    (
        lambda actions, contexts: actions["en"][
            ActionFamily.PERSONNEL_ROLE
        ].pop(ActionState.REMOVED),
        lambda actions, contexts: actions["en"][
            ActionFamily.PERSONNEL_ROLE
        ].__setitem__(ActionState.APPROVED, (r"approved",)),
        lambda actions, contexts: actions["en"][
            ActionFamily.PERSONNEL_ROLE
        ].__setitem__(ActionState.APPOINTED, ()),
        lambda actions, contexts: actions["en"][
            ActionFamily.PERSONNEL_ROLE
        ].__setitem__(ActionState.APPOINTED, ("",)),
        lambda actions, contexts: actions["en"][
            ActionFamily.PERSONNEL_ROLE
        ].__setitem__(ActionState.APPOINTED, ("(",)),
        lambda actions, contexts: contexts["en"].pop(
            ActionFamily.PERSONNEL_ROLE
        ),
        lambda actions, contexts: contexts["en"].__setitem__(
            ActionFamily.PERSONNEL_ROLE, ("",)
        ),
    ),
)
def test_validate_action_configuration_rejects_invalid_tables(
    monkeypatch, mutate
):
    import app.services.action_evidence as action_evidence

    actions = _copy_actions(action_evidence._ACTIONS)
    contexts = _copy_contexts(action_evidence._CONTEXTS)
    mutate(actions, contexts)
    monkeypatch.setattr(action_evidence, "_ACTIONS", actions)
    monkeypatch.setattr(action_evidence, "_CONTEXTS", contexts)

    with pytest.raises(ValueError):
        action_evidence.validate_action_configuration()
