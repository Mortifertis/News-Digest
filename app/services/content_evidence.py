import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from app.db.models import Article

_TOKEN_PATTERN = re.compile(r"[^\W_]+(?:-[^\W_]+)*", re.UNICODE)
_STOP_WORDS = frozenset(
    {
        "live", "liveblog", "breaking", "latest", "update", "updates",
        "direct", "directe", "urgent", "прямой", "эфир", "срочно",
        "обновление", "the", "with", "from", "that", "this", "dans",
        "pour", "avec", "sont", "который", "после",
    }
)


@dataclass(frozen=True)
class ContentAnchors:
    values: tuple[str, ...]

    @property
    def count(self) -> int:
        return len(self.values)


@dataclass(frozen=True)
class EventMarkers:
    quarters: tuple[str, ...]
    years: tuple[str, ...]
    percentages: tuple[str, ...]

    @property
    def values(self) -> tuple[str, ...]:
        values = (
            *(f"quarter:{value}" for value in self.quarters),
            *(f"year:{value}" for value in self.years),
            *(f"percentage:{value}" for value in self.percentages),
        )
        return tuple(sorted(set(values)))


class MarkerCategory(StrEnum):
    QUARTER = "quarter"
    YEAR = "year"
    PERCENTAGE = "percentage"


@dataclass(frozen=True)
class MarkerComparison:
    shared: tuple[str, ...]
    conflicting_categories: tuple[MarkerCategory, ...]


@dataclass(frozen=True)
class ShortContentQuality:
    normalized_title_length: int
    anchor_count: int
    informative: bool


def normalize_evidence_text(value: str) -> str:
    return unicodedata.normalize("NFKC", value).lower()


def _english_stem(token: str) -> str:
    for suffix in ("less", "ing", "ed", "es", "s"):
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            return token[:-len(suffix)]
    return token


def _anchor_key(token: str) -> str:
    token = _english_stem(token)
    token = "".join(
        character
        for character in unicodedata.normalize("NFKD", token)
        if not unicodedata.combining(character)
    )
    return token if len(token) <= 5 or "-" in token else token[:5]


def _anchor_map(title: str, summary: str) -> dict[str, set[str]]:
    text = normalize_evidence_text(f"{title} {summary}")
    anchors: dict[str, set[str]] = {}
    for token in _TOKEN_PATTERN.findall(text):
        if len(token) < 4 or token in _STOP_WORDS:
            continue
        anchors.setdefault(_anchor_key(token), set()).add(token)
    return anchors


def extract_content_anchors(title: str, summary: str) -> ContentAnchors:
    anchors = _anchor_map(title, summary)
    return ContentAnchors(tuple(
        sorted(min(words) for words in anchors.values())
    ))


def evaluate_short_content_quality(
    title: str,
    summary: str,
) -> ShortContentQuality:
    title_length = len(normalize_evidence_text(title).strip())
    anchor_count = extract_content_anchors(title, summary).count
    return ShortContentQuality(
        normalized_title_length=title_length,
        anchor_count=anchor_count,
        informative=title_length >= 20 and anchor_count >= 2,
    )


def compare_event_markers(
    first: EventMarkers,
    second: EventMarkers,
) -> MarkerComparison:
    shared: list[str] = []
    conflicts: list[MarkerCategory] = []
    categories = (
        (MarkerCategory.QUARTER, first.quarters, second.quarters),
        (MarkerCategory.YEAR, first.years, second.years),
        (MarkerCategory.PERCENTAGE, first.percentages, second.percentages),
    )
    for category, left, right in categories:
        intersection = set(left) & set(right)
        shared.extend(f"{category.value}:{value}" for value in intersection)
        if left and right and not intersection:
            conflicts.append(category)
    return MarkerComparison(tuple(sorted(shared)), tuple(conflicts))


def shared_content_anchors(
    first: Article,
    second: Article,
) -> tuple[str, ...]:
    first_anchors = _anchor_map(first.title, first.summary)
    second_anchors = _anchor_map(second.title, second.summary)
    return tuple(sorted(
        min(first_anchors[key] | second_anchors[key])
        for key in first_anchors.keys() & second_anchors.keys()
    ))


_QUARTER_PATTERNS = {
    "en": (
        r"\bq([1-4])\b",
        r"\b(first|second|third|fourth|1st|2nd|3rd|4th) quarter\b",
    ),
    "fr": (
        r"\bt([1-4])\b",
        r"\b(premier|deuxième|troisième|quatrième|1er|2e|3e|4e) "
        r"trimestre\b",
    ),
    "ru": (
        r"\b([1-4])(?:-й|ый)? квартал(?:а|е)?\b",
        r"\b(первый|второй|третий|четвёртый|первого|второго|третьего|"
        r"четвёртого|первом|втором|третьем|четвёртом) "
        r"квартал(?:а|е)?\b",
    ),
}
_QUARTER_WORDS = {
    "first": 1, "1st": 1, "premier": 1, "1er": 1,
    "первый": 1, "первого": 1,
    "первом": 1,
    "second": 2, "2nd": 2, "deuxième": 2, "2e": 2,
    "второй": 2, "второго": 2,
    "втором": 2,
    "third": 3, "3rd": 3, "troisième": 3, "3e": 3,
    "третий": 3, "третьего": 3,
    "третьем": 3,
    "fourth": 4, "4th": 4, "quatrième": 4, "4e": 4,
    "четвёртый": 4, "четвёртого": 4,
    "четвёртом": 4,
}
_PERCENT_PATTERN = re.compile(
    r"(?<!\d)(\d+(?:[.,]\d+)?)\s*"
    r"(?:%|percent\b|pour cent\b|процент(?:а|ов)?\b)"
)


def extract_event_markers(
    title: str,
    summary: str,
    language: str,
) -> EventMarkers:
    text = normalize_evidence_text(f"{title} {summary}")
    quarters: set[str] = set()
    for pattern in _QUARTER_PATTERNS.get(language, ()):
        for value in re.findall(pattern, text):
            number = int(value) if value.isdigit() else _QUARTER_WORDS[value]
            quarters.add(f"q{number}")
    years = {
        value for value in re.findall(
            r"(?<!\d)(?:19\d{2}|20\d{2}|2100)(?!\d)", text
        )
        if 1900 <= int(value) <= 2100
    }
    percentages = {
        format(Decimal(value.replace(",", ".")).normalize(), "f")
        for value in _PERCENT_PATTERN.findall(text)
    }
    return EventMarkers(
        tuple(sorted(quarters)), tuple(sorted(years)),
        tuple(sorted(percentages)),
    )
