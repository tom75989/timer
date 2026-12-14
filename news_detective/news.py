"""Polls the FinancialJuice RSS feed and stamps each new headline with the time we first saw it."""
import asyncio
import logging
import time
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

import httpx

from .db import now_ms

log = logging.getLogger("news")
UA = "Mozilla/5.0 (compatible; news-detective/0.1)"


def parse_rss(text):
    items = []
    root = ET.fromstring(text)
    for it in root.iter("item"):
        guid = (it.findtext("guid") or "").strip()
        title = (it.findtext("title") or "").strip()
        if title.startswith("FinancialJuice:"):
            title = title[len("FinancialJuice:"):].strip()
        try:
            pub = int(parsedate_to_datetime(it.findtext("pubDate")).timestamp() * 1000)
        except (TypeError, ValueError):
            pub = None
        if guid and title:
            items.append({"guid": guid, "title": title, "pub_ms": pub})
    return items


async def poll_loop(cfg, db, on_new):
    seen = {r[0] for r in db.execute("SELECT guid FROM headlines")}
    first = True  # anything unseen on the first poll after start-up arrived while we were down
    penalty = 0.0  # extra wait after a 429; FinancialJuice throttles at roughly 6-8 requests a minute
    async with httpx.AsyncClient(headers={"User-Agent": UA}, timeout=10) as client:
        while True:
            started = time.monotonic()
            try:
                r = await client.get(cfg.rss_url)
                recv = now_ms()
                if r.status_code == 429:
                    penalty = min(max(penalty * 2, cfg.poll_seconds), 120.0)
                    log.warning("rss 429 (rate limited); backing off %.0fs", penalty)
                    await asyncio.sleep(penalty)
                    continue
                penalty = 0.0
                r.raise_for_status()
                items = parse_rss(r.text)
            except Exception as e:
                log.warning("rss poll failed: %r", e)
                items, recv = [], now_ms()
            new = [i for i in reversed(items) if i["guid"] not in seen]
            for h in new:
                seen.add(h["guid"])
                h["recv_ms"] = recv
                h["status"] = "backlog" if first else "pending"
                db.execute("INSERT OR IGNORE INTO headlines (guid,title,pub_ms,recv_ms,status) "
                           "VALUES (?,?,?,?,?)", (h["guid"], h["title"], h["pub_ms"], recv, h["status"]))
            db.commit()
            if first:
                log.info("rss: %d backlog headlines ignored", len(new))
            else:
                for h in new:
                    lag = (recv - h["pub_ms"]) / 1000 if h["pub_ms"] else float("nan")
                    log.info("headline (+%.1fs after pub): %s", lag, h["title"])
                    on_new(h)
            first = False
            await asyncio.sleep(max(0.0, cfg.poll_seconds - (time.monotonic() - started)))
