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
    path = unquote(urlsplit(url).path)
    if path in {"", "/"}:
        return True
    basename = path.rstrip("/").rsplit("/", 1)[-1].lower()
    for extension in REUSABLE_URL_EXTENSIONS:
        if basename.endswith(extension):
            basename = basename[: -len(extension)]
            break
    return basename in REUSABLE_URL_BASENAMES
