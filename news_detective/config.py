import os
from dataclasses import dataclass, field


def _env(name, default, cast=str):
    v = os.environ.get(name)
    return cast(v) if v not in (None, "") else default


@dataclass(frozen=True)
class Config:
    db_path: str = field(default_factory=lambda: _env("ND_DB", "data/news_detective.sqlite"))
    rss_url: str = field(default_factory=lambda: _env("ND_RSS_URL", "https://www.financialjuice.com/feed.ashx?xy=rss"))
    poll_seconds: float = field(default_factory=lambda: _env("ND_POLL_SECONDS", 10.0, float))
    model: str = field(default_factory=lambda: _env("ND_MODEL", "claude-haiku-5-5"))
    # Market universe
    max_markets: int = field(default_factory=lambda: _env("ND_MAX_MARKETS", 400, int))
    min_volume_24h: float = field(default_factory=lambda: _env("ND_MIN_VOLUME_24H", 2000.0, float))
    max_spread: float = field(default_factory=lambda: _env("ND_MAX_SPREAD", 0.10, float))
    exclude_tags: tuple = field(default_factory=lambda: tuple(
        _env("ND_EXCLUDE_TAGS", "sports,esports", str).split(",")))
    universe_refresh_s: int = field(default_factory=lambda: _env("ND_UNIVERSE_REFRESH_S", 900, int))
    # Analysis windows
    pre_window_s: int = field(default_factory=lambda: _env("ND_PRE_WINDOW_S", 600, int))
    post_window_s: int = field(default_factory=lambda: _env("ND_POST_WINDOW_S", 1800, int))
    min_move: float = field(default_factory=lambda: _env("ND_MIN_MOVE", 0.02, float))
    min_confidence: float = field(default_factory=lambda: _env("ND_MIN_CONFIDENCE", 0.5, float))
    # How long it would take us to act after receiving the headline (ms), on top of the model's latency
    reaction_ms: int = field(default_factory=lambda: _env("ND_REACTION_MS", 500, int))
    quote_retention_days: int = field(default_factory=lambda: _env("ND_QUOTE_RETENTION_DAYS", 14, int))
