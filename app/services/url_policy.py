from urllib.parse import unquote, urlsplit

REUSABLE_URL_BASENAMES = frozenset(
    {
        "live",
        "liveblog",
        "live-blog",
        "latest",
        "latest-news",
        "updates",
        "live-updates",
        "breaking",
        "breaking-news",
        "stream",
        "rolling",
        "news-live",
    }
)
REUSABLE_URL_EXTENSIONS = (".html", ".htm", ".php", ".aspx")


def is_reusable_canonical_url(url: str) -> bool:
    """Return whether a canonical URL conservatively identifies a stream."""
    if not url:
        return False
    path = unquote(urlsplit(url).path).rstrip("/")
    if path in {"", "/"}:
        return True
    segments = [segment.lower() for segment in path.split("/") if segment]
    return any(_reusable_segment(segment) for segment in segments)


def _reusable_segment(segment: str) -> bool:
    """Return whether one decoded, lower-case path segment is reusable."""
    for extension in REUSABLE_URL_EXTENSIONS:
        if segment.endswith(extension):
            segment = segment[: -len(extension)]
            break
    return segment in REUSABLE_URL_BASENAMES
