import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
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


@dataclass(frozen=True, kw_only=True)
class EventMarkers:
    quarters: tuple[str, ...] = ()
    years: tuple[str, ...] = ()
    percentages: tuple[str, ...] = ()
    dates: tuple[str, ...] = ()
    numbers: tuple[str, ...] = ()

    @property
    def values(self) -> tuple[str, ...]:
        values = (
            *(f"quarter:{value}" for value in self.quarters),
            *(f"year:{value}" for value in self.years),
            *(f"percentage:{value}" for value in self.percentages),
            *(f"{('date' if len(value) == 10 else 'month-day')}:{value}"
              for value in self.dates),
            *(f"number:{value}" for value in self.numbers),
        )
        return tuple(sorted(set(values)))


class MarkerCategory(StrEnum):
    QUARTER = "quarter"
    YEAR = "year"
    PERCENTAGE = "percentage"
    DATE = "date"


@dataclass(frozen=True)
class MarkerComparison:
    shared_identity_markers: tuple[str, ...]
    conflicting_categories: tuple[MarkerCategory, ...]
    shared_numbers: tuple[str, ...]
    differing_numbers: tuple[str, ...]

    @property
    def shared(self) -> tuple[str, ...]:
        """Backward-compatible name for identity markers."""
        return self.shared_identity_markers


@dataclass(frozen=True)
class ArticleMarkerEvidence:
    input_markers: EventMarkers
    candidate_markers: EventMarkers
    comparison: MarkerComparison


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
        (MarkerCategory.DATE, first.dates, second.dates),
    )
    for category, left, right in categories:
        intersection = set(left) & set(right)
        shared.extend(f"{category.value}:{value}" for value in intersection)
        if left and right and not intersection:
            conflicts.append(category)
    shared_numbers = tuple(sorted(set(first.numbers) & set(second.numbers)))
    differing_numbers = tuple(sorted(
        set(first.numbers) ^ set(second.numbers)
    ))
    return MarkerComparison(
        tuple(sorted(shared)), tuple(conflicts), shared_numbers,
        differing_numbers,
    )


def compare_article_event_markers(
    article: Article,
    candidate: Article,
) -> ArticleMarkerEvidence:
    input_markers = extract_event_markers(
        article.title, article.summary, article.language
    )
    candidate_markers = extract_event_markers(
        candidate.title, candidate.summary, candidate.language
    )
    return ArticleMarkerEvidence(
        input_markers,
        candidate_markers,
        compare_event_markers(input_markers, candidate_markers),
    )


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

_MONTHS = {
    **dict.fromkeys(("january", "janvier", "января"), 1),
    **dict.fromkeys(("february", "février", "fevrier", "февраля"), 2),
    **dict.fromkeys(("march", "mars", "марта"), 3),
    **dict.fromkeys(("april", "avril", "апреля"), 4),
    **dict.fromkeys(("may", "mai", "мая"), 5),
    **dict.fromkeys(("june", "juin", "июня"), 6),
    **dict.fromkeys(("july", "juillet", "июля"), 7),
    **dict.fromkeys(("august", "août", "aout", "августа"), 8),
    **dict.fromkeys(("september", "septembre", "сентября"), 9),
    **dict.fromkeys(("october", "octobre", "октября"), 10),
    **dict.fromkeys(("november", "novembre", "ноября"), 11),
    **dict.fromkeys(("december", "décembre", "decembre", "декабря"), 12),
}
_MONTH_NAMES = "|".join(sorted(map(re.escape, _MONTHS), key=len,
                                  reverse=True))
_DATE_PATTERNS = (
    re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)"),
    re.compile(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.(\d{4})(?!\d)"),
    re.compile(rf"\b({_MONTH_NAMES})\s+(\d{{1,2}})(?:,?\s+(\d{{4}}))?\b"),
    re.compile(rf"(?<!\d)(\d{{1,2}})\s+({_MONTH_NAMES})(?:\s+(\d{{4}}))?\b"),
)


def _extract_dates(text: str) -> tuple[set[str], list[tuple[int, int]]]:
    values: set[str] = set()
    spans: list[tuple[int, int]] = []
    for index, pattern in enumerate(_DATE_PATTERNS):
        for match in pattern.finditer(text):
            groups = match.groups()
            if index == 0:
                year, month, day = map(int, groups)
            elif index == 1:
                day, month, year = map(int, groups)
            elif index == 2:
                month = _MONTHS[groups[0]]
                day = int(groups[1])
                year = int(groups[2]) if groups[2] else None
            else:
                day = int(groups[0])
                month = _MONTHS[groups[1]]
                year = int(groups[2]) if groups[2] else None
            try:
                date(year or 2000, month, day)
            except ValueError:
                continue
            values.add(
                f"{year:04d}-{month:02d}-{day:02d}"
                if year else f"{month:02d}-{day:02d}"
            )
            spans.append(match.span())
    return values, spans


def _normalized_numbers(
    text: str,
    excluded: list[tuple[int, int]],
) -> set[str]:
    numbers: set[str] = set()
    for match in re.finditer(r"(?<![\w])\d+(?:[.,]\d+)?(?![\w])", text):
        if any(start <= match.start() and match.end() <= end
               for start, end in excluded):
            continue
        try:
            numbers.add(format(
                Decimal(match.group().replace(",", ".")).normalize(), "f"
            ))
        except InvalidOperation:
            continue
    return numbers


def extract_event_markers(
    title: str,
    summary: str,
    language: str,
) -> EventMarkers:
    normalized_title = normalize_evidence_text(title)
    text = normalize_evidence_text(f"{title} {summary}")
    dates, date_spans = _extract_dates(text)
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
    title_dates, title_date_spans = _extract_dates(normalized_title)
    excluded = list(title_date_spans)
    excluded.extend(match.span() for match in _PERCENT_PATTERN.finditer(
        normalized_title
    ))
    excluded.extend(match.span() for match in re.finditer(
        r"(?<!\d)(?:19\d{2}|20\d{2}|2100)(?!\d)", normalized_title
    ))
    for pattern in _QUARTER_PATTERNS.get(language, ()):
        excluded.extend(match.span() for match in re.finditer(
            pattern, normalized_title
        ))
    numbers = _normalized_numbers(normalized_title, excluded)
    return EventMarkers(
        quarters=tuple(sorted(quarters)),
        years=tuple(sorted(years)),
        percentages=tuple(sorted(percentages)),
        dates=tuple(sorted(dates | title_dates)),
        numbers=tuple(sorted(numbers)),
    )
