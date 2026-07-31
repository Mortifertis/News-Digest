import pytest

from app.services.url_policy import is_reusable_canonical_url


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/",
        "https://example.com/live",
        "https://example.com/news/live",
        "https://example.com/LIVE",
        "https://example.com/live.html",
        "https://example.com/world/live-updates",
        "https://example.com/latest-news?region=eu",
        "https://example.com/%6c%69%76%65",
    ],
)
def test_reusable_canonical_urls(url: str) -> None:
    assert is_reusable_canonical_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "https://example.com/sports/liverpool",
        "https://example.com/music/live-concert-review",
        "https://example.com/news/latest-budget-report",
        "https://example.com/archive/delivery",
        "https://example.com/2026/07/31/election-result",
        "https://example.com/articles/breaking-the-cycle",
        "https://live.example.com/article",
        "https://example.com/news/update-analysis",
    ],
)
def test_non_reusable_canonical_urls(url: str) -> None:
    assert not is_reusable_canonical_url(url)
