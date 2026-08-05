"""Conservative, multilingual action-polarity evidence."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from app.db.models import Article
from app.services.content_evidence import normalize_evidence_text


class ActionFamily(StrEnum):
    PERSONNEL_ROLE = "personnel_role"
    DECISION_OUTCOME = "decision_outcome"
    POLICY_RATE = "policy_rate"


class ActionState(StrEnum):
    APPOINTED = "appointed"
    REMOVED = "removed"
    APPROVED = "approved"
    REJECTED = "rejected"
    RAISED = "raised"
    LOWERED = "lowered"
    HELD = "held"


class ActionEvidenceSource(StrEnum):
    TITLE = "title"
    SUMMARY = "summary"


ACTION_STATES_BY_FAMILY: Mapping[ActionFamily, frozenset[ActionState]] = (
    MappingProxyType({
        ActionFamily.PERSONNEL_ROLE: frozenset((
            ActionState.APPOINTED,
            ActionState.REMOVED,
        )),
        ActionFamily.DECISION_OUTCOME: frozenset((
            ActionState.APPROVED,
            ActionState.REJECTED,
        )),
        ActionFamily.POLICY_RATE: frozenset((
            ActionState.RAISED,
            ActionState.LOWERED,
            ActionState.HELD,
        )),
    })
)


@dataclass(frozen=True)
class ActionMention:
    family: ActionFamily
    state: ActionState
    source: ActionEvidenceSource
    matched_text: str


@dataclass(frozen=True)
class ResolvedActionState:
    family: ActionFamily
    state: ActionState
    source: ActionEvidenceSource


@dataclass(frozen=True)
class ArticleActionProfile:
    title_mentions: tuple[ActionMention, ...]
    summary_mentions: tuple[ActionMention, ...]
    resolved_states: tuple[ResolvedActionState, ...]
    ambiguous_families: tuple[ActionFamily, ...]


@dataclass(frozen=True)
class ActionConflict:
    family: ActionFamily
    input_state: ActionState
    candidate_state: ActionState


@dataclass(frozen=True)
class ActionComparison:
    input_profile: ArticleActionProfile
    candidate_profile: ArticleActionProfile
    shared_states: tuple[str, ...]
    conflicts: tuple[ActionConflict, ...]


_ACTIONS = {
    "en": {
        ActionFamily.PERSONNEL_ROLE: {
            ActionState.APPOINTED: (
                r"appoint(?:s|ed|ment)?", r"nominat(?:e|es|ed)",
                r"nam(?:e|es|ed)\b.{0,60}\bas",
            ),
            ActionState.REMOVED: (
                r"dismiss(?:es|ed)?", r"fir(?:e|es|ed)",
                r"sack(?:s|ed)?", r"oust(?:s|ed)?",
                r"remov(?:e|ed)\b.{0,60}\bfrom office",
            ),
        },
        ActionFamily.DECISION_OUTCOME: {
            ActionState.APPROVED: (
                r"approv(?:e|es|ed)", r"adopt(?:s|ed)?",
                r"passes (?:proposal|bill)",
            ),
            ActionState.REJECTED: (
                r"reject(?:s|ed)?", r"vot(?:es|ed) down",
                r"blocks (?:proposal|bill)",
            ),
        },
        ActionFamily.POLICY_RATE: {
            ActionState.RAISED: (
                r"rais(?:es|ed)", r"hik(?:es|ed)",
                r"increas(?:es|ed)",
            ),
            ActionState.LOWERED: (
                r"cuts?", r"lower(?:s|ed)", r"reduc(?:es|ed)",
            ),
            ActionState.HELD: (
                r"holds?", r"held", r"keeps?", r"kept",
                r"maintain(?:s|ed)", r"le(?:aves|ft) unchanged",
            ),
        },
    },
    "fr": {
        ActionFamily.PERSONNEL_ROLE: {
            ActionState.APPOINTED: (
                r"nomm(?:e|é|ée)", r"nomination",
                r"désign(?:e|é|ée)",
            ),
            ActionState.REMOVED: (
                r"limog(?:e|é|ée)", r"révoqu(?:e|é|ée)",
                r"destitu(?:e|é|ée)", r"écart(?:e|é|ée)",
            ),
        },
        ActionFamily.DECISION_OUTCOME: {
            ActionState.APPROVED: (
                r"approuv(?:e|é|ée)", r"adopt(?:e|é|ée)",
            ),
            ActionState.REJECTED: (
                r"rejet(?:te|é|ée)", r"refus(?:e|é|ée)",
            ),
        },
        ActionFamily.POLICY_RATE: {
            ActionState.RAISED: (
                r"relève", r"relevé(?:e)?",
                r"augment(?:e|é)", r"hausse",
            ),
            ActionState.LOWERED: (
                r"abaiss(?:e|é)", r"réduit(?:e)?", r"baisse",
            ),
            ActionState.HELD: (
                r"maint(?:ient|enu)", r"conserv(?:e|é)",
                r"laiss(?:e|é) inchangé",
            ),
        },
    },
    "ru": {
        ActionFamily.PERSONNEL_ROLE: {
            ActionState.APPOINTED: (
                r"назнач(?:ил|ила|или|ен|ена|ено|ены|ение)",
            ),
            ActionState.REMOVED: (
                r"увол(?:ил|ила|или|ен|ена|ены)",
                r"снят(?:а)? с должности",
                r"освобожд(?:ён|ена) от должности",
                r"отправлен(?:а)? в отставку",
            ),
        },
        ActionFamily.DECISION_OUTCOME: {
            ActionState.APPROVED: (
                r"одобр(?:ил|ила|или|ен|ена)",
                r"прин(?:ял|яла|яли|ят|ята)",
                r"утверд(?:ил|ила|или)",
                r"утвержд(?:ён|ен|ена|ено|ены)",
            ),
            ActionState.REJECTED: (
                r"отклонил(?:а|и)?", r"отклонён|отклонена",
                r"заблокировал(?:а|и)?",
            ),
        },
        ActionFamily.POLICY_RATE: {
            ActionState.RAISED: (
                r"повысил(?:а|и)?|повышена",
                r"увеличил(?:а|и)?",
            ),
            ActionState.LOWERED: (
                r"снизил(?:а|и)?|снижена", r"понизил(?:а|и)?",
            ),
            ActionState.HELD: (
                r"сохранил(?:а|и)?",
                r"оставил(?:а|и)? без изменений",
            ),
        },
    },
}

_CONTEXTS = {
    "en": {
        ActionFamily.PERSONNEL_ROLE: (
            "minister", "secretary", "director", "chief", "governor",
            "mayor", "chair", "chairman", "chairwoman", "president",
            "prime minister", "ceo", "head of",
        ),
        ActionFamily.DECISION_OUTCOME: (
            "bill", "proposal", "plan", "measure", "resolution",
            "application", "deal", "agreement", "referendum",
        ),
        ActionFamily.POLICY_RATE: (
            "interest rate", "benchmark rate", "policy rate",
            "borrowing cost", "central bank", "fed rate", "bank rate",
            "federal reserve", "reserve bank",
            "monetary policy committee", "ecb", "bank of england",
        ),
    },
    "fr": {
        ActionFamily.PERSONNEL_ROLE: (
            "ministre", "secrétaire", "directeur", "directrice",
            "président", "présidente", "maire", "chef", "gouverneur",
            "gouverneure", "pdg",
        ),
        ActionFamily.DECISION_OUTCOME: (
            "projet", "loi", "mesure", "résolution", "demande",
            "accord", "plan",
        ),
        ActionFamily.POLICY_RATE: (
            "taux directeur", "taux d’intérêt", "coût du crédit",
            "banque centrale", "banque centrale européenne", "bce",
            "réserve fédérale", "conseil des gouverneurs",
        ),
    },
    "ru": {
        ActionFamily.PERSONNEL_ROLE: (
            "министр", "министра", "министром", "директор", "директора",
            "директором", "глава", "главой", "губернатор",
            "губернатора", "мэр", "мэра", "председатель",
            "председателя", "руководитель", "руководителя",
        ),
        ActionFamily.DECISION_OUTCOME: (
            "закон", "законопроект", "проект", "план", "резолюция",
            "заявка", "соглашение", "мера",
        ),
        ActionFamily.POLICY_RATE: (
            "ставка", "ставку", "ставки", "ключевая ставка",
            "процентная ставка", "стоимость заимствований",
            "центральный банк", "центробанк", "банк россии",
            "цб", "фрс", "ецб",
        ),
    },
}


def validate_action_configuration() -> None:
    """Validate static action evidence pattern configuration."""
    supported_languages = ("en", "fr", "ru")
    expected_families = set(ActionFamily)

    for language in supported_languages:
        family_patterns = _ACTIONS.get(language)
        if family_patterns is None:
            raise ValueError(
                f"missing action patterns for language: {language}"
            )

        configured_families = set(family_patterns)
        if configured_families != expected_families:
            missing = expected_families - configured_families
            extra = configured_families - expected_families
            details = _format_configuration_difference(missing, extra)
            raise ValueError(
                f"invalid action families for {language}: {details}"
            )

        family_contexts = _CONTEXTS.get(language)
        if family_contexts is None:
            raise ValueError(f"missing contexts for language: {language}")
        context_families = set(family_contexts)
        if context_families != expected_families:
            missing = expected_families - context_families
            extra = context_families - expected_families
            details = _format_configuration_difference(missing, extra)
            raise ValueError(
                f"invalid context families for {language}: {details}"
            )

        for family in ActionFamily:
            states = family_patterns[family]
            configured_states = set(states)
            expected_states = ACTION_STATES_BY_FAMILY[family]
            if configured_states != expected_states:
                missing = expected_states - configured_states
                extra = configured_states - expected_states
                details = _format_configuration_difference(missing, extra)
                raise ValueError(
                    f"invalid states for {language}:{family.value}: "
                    f"{details}"
                )

            contexts = family_contexts[family]
            if not contexts:
                raise ValueError(
                    f"missing contexts for {language}:{family.value}"
                )
            for context in contexts:
                if not isinstance(context, str) or not context:
                    raise ValueError(
                        f"invalid context for {language}:{family.value}"
                    )

            for state in expected_states:
                patterns = states[state]
                if not patterns:
                    raise ValueError(
                        f"missing patterns for {language}:"
                        f"{family.value}:{state.value}"
                    )
                for pattern in patterns:
                    if not isinstance(pattern, str) or not pattern:
                        raise ValueError(
                            f"invalid pattern for {language}:"
                            f"{family.value}:{state.value}"
                        )
                    try:
                        re.compile(pattern)
                    except re.error as exc:
                        raise ValueError(
                            f"invalid regex for {language}:"
                            f"{family.value}:{state.value}:{pattern}"
                        ) from exc


def _format_configuration_difference(
    missing: set[StrEnum], extra: set[StrEnum]
) -> str:
    """Return deterministic configuration difference details."""
    parts = []
    if missing:
        names = ", ".join(sorted(item.value for item in missing))
        parts.append(f"missing={names}")
    if extra:
        names = ", ".join(sorted(item.value for item in extra))
        parts.append(f"extra={names}")
    return "; ".join(parts) or "no difference"


validate_action_configuration()


def _mentions(
    text: str, language: str, source: ActionEvidenceSource
) -> tuple[ActionMention, ...]:
    text = normalize_evidence_text(text)
    language = language.split("-", 1)[0].lower()
    actions = _ACTIONS.get(language, {})
    contexts = _CONTEXTS.get(language, {})
    found: set[ActionMention] = set()
    for family, states in actions.items():
        context = contexts[family]
        if not any(
            re.search(rf"\b{re.escape(word)}\b", text) for word in context
        ):
            continue
        for state, patterns in states.items():
            for pattern in patterns:
                for match in re.finditer(rf"\b(?:{pattern})\b", text):
                    found.add(ActionMention(
                        family, state, source, match.group(0)
                    ))
    return tuple(sorted(found, key=lambda item: (
        item.family.value, item.state.value, item.source.value,
        item.matched_text,
    )))


def extract_action_profile(
    title: str, summary: str, language: str
) -> ArticleActionProfile:
    title_mentions = _mentions(title, language, ActionEvidenceSource.TITLE)
    summary_mentions = _mentions(
        summary, language, ActionEvidenceSource.SUMMARY
    )
    resolved: list[ResolvedActionState] = []
    ambiguous: list[ActionFamily] = []
    for family in ActionFamily:
        title_states = {item.state for item in title_mentions
                        if item.family is family}
        summary_states = {item.state for item in summary_mentions
                          if item.family is family}
        states = title_states or summary_states
        source = (ActionEvidenceSource.TITLE if title_states
                  else ActionEvidenceSource.SUMMARY)
        if len(states) == 1:
            resolved.append(ResolvedActionState(family, states.pop(), source))
        elif len(states) > 1:
            ambiguous.append(family)
    return ArticleActionProfile(
        title_mentions, summary_mentions, tuple(resolved), tuple(ambiguous)
    )


def extract_article_action_profile(article: Article) -> ArticleActionProfile:
    return extract_action_profile(
        article.title, article.summary, article.language
    )


def compare_article_actions(
    article: Article, candidate: Article
) -> ActionComparison:
    input_profile = extract_article_action_profile(article)
    candidate_profile = extract_article_action_profile(candidate)
    left = {item.family: item.state for item in input_profile.resolved_states}
    right = {
        item.family: item.state for item in candidate_profile.resolved_states
    }
    shared = tuple(sorted(
        f"{family.value}:{left[family].value}"
        for family in left.keys() & right.keys()
        if left[family] is right[family]
    ))
    conflicts = tuple(
        ActionConflict(family, left[family], right[family])
        for family in ActionFamily
        if family in left
        and family in right
        and left[family] is not right[family]
    )
    return ActionComparison(
        input_profile, candidate_profile, shared, conflicts
    )
