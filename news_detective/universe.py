"""Picks which Polymarket markets to watch: liquid, non-sports, order book live."""
import json
import logging

import httpx

GAMMA = "https://gamma-api.polymarket.com/events"
log = logging.getLogger("universe")


async def fetch_universe(cfg, client: httpx.AsyncClient):
    excluded = {t.strip().lower() for t in cfg.exclude_tags if t.strip()}
    picked = []
    for offset in range(0, 1000, 100):
        r = await client.get(GAMMA, params={
            "active": "true", "closed": "false", "order": "volume24hr",
            "ascending": "false", "limit": 100, "offset": offset})
        r.raise_for_status()
        events = r.json()
        if not events:
            break
        for e in events:
            tags = {(t.get("slug") or "").lower() for t in e.get("tags") or []}
            if tags & excluded:
                continue
            for m in e.get("markets") or []:
                if not (m.get("active") and not m.get("closed") and m.get("acceptingOrders")
                        and m.get("enableOrderBook")):
                    continue
                try:
                    tokens = json.loads(m.get("clobTokenIds") or "[]")
                except ValueError:
                    continue
                vol = float(m.get("volume24hr") or 0)
                bid, ask = m.get("bestBid"), m.get("bestAsk")
                if not tokens or vol < cfg.min_volume_24h:
                    continue
                if bid is not None and ask is not None and float(ask) - float(bid) > cfg.max_spread:
                    continue
                picked.append({
                    "market_id": str(m["id"]), "question": m.get("question") or "",
                    "event_title": e.get("title") or "", "slug": m.get("slug") or "",
                    "token_yes": tokens[0], "volume_24h": vol,
                    "end_date": (m.get("endDate") or "")[:10]})
        if len(picked) >= cfg.max_markets * 2:
            break
    picked.sort(key=lambda x: -x["volume_24h"])
    picked = picked[: cfg.max_markets]
    # Stable order so the model's cached market list only changes when the set changes.
    picked.sort(key=lambda x: (x["event_title"], x["market_id"]))
    log.info("universe: %d markets", len(picked))
    return picked
