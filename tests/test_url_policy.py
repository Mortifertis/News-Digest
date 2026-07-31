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
        "https://example.com/live/harborview",
        "https://example.com/news/live/elections",
        "https://example.com/world/live/storm-petra/",
        "https://example.com/liveblog/election-2026",
        "https://example.com/updates/city-council",
        "https://example.com/breaking/harbor-fire.aspx",
        "https://example.com/LIVE/Harborview",
        "https://example.com/%6C%69%76%65/harborview",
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
        "https://example.com/liverpool/news",
        "https://example.com/updates-from-last-year",
    ],
)
def test_non_reusable_canonical_urls(url: str) -> None:
    assert not is_reusable_canonical_url(url)
