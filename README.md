# News detective

Watches the FinancialJuice headline feed and about 400 liquid, non-sports Polymarket markets. When a headline lands, Claude Haiku picks the markets it could move. Thirty minutes later, the bot measures **when** each market moved compared with when we received the headline. It **places no orders**.

## What it measures, per (headline, market) pair

| Field | Meaning |
|---|---|
| FJ publish → our receipt | FinancialJuice's own timestamp vs when our poll saw it |
| Share of move done at receipt | 0% = market hadn't moved yet, 100% = already fully priced |
| Lag to 25% / 50% / 90% of move | Seconds after our receipt (negative = market got there first) |
| Money left on the table | Cents/share from crossing the spread after Haiku answers, marked at the +30 min mid |
| Base rate | How often a random 40-min window moves as much; if it's close to the news rate, the matches are noise |

## Run

```
pip install -r requirements.txt
export ANTHROPIC_API_KEY=...
python -m news_detective run       # long-running
python -m news_detective report    # any time; --hours 24, --min-confidence 0.7
```

Deploy on a server with `sudo ./deploy/install.sh` (systemd unit `news-detective`).

## Settings (environment variables)

| Variable | Default | |
|---|---|---|
| `ND_POLL_SECONDS` | 10 | The free RSS returns 429s at about 6–8 requests/min; 10s is the fastest that mostly works |
| `ND_MAX_MARKETS` | 400 | Markets watched, by 24h volume |
| `ND_EXCLUDE_TAGS` | sports,esports | Polymarket event tags to skip |
| `ND_MIN_MOVE` | 0.02 | A move smaller than this (2c) doesn't count |
| `ND_PRE_WINDOW_S` / `ND_POST_WINDOW_S` | 600 / 1800 | Baseline before, measurement after |
| `ND_MIN_CONFIDENCE` | 0.5 | Report filter on Haiku's relevance score |
| `ND_MODEL` | claude-haiku-5-5 | |
| `ND_QUOTE_RETENTION_DAYS` | 14 | Tape is roughly 3k quote changes/min |
