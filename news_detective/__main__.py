"""python -m news_detective run | report"""
import argparse
import asyncio
import logging
import random
import sys
import time

import httpx

from .analyze import analyse
from .config import Config
from .db import DB, now_ms
from .matcher import Matcher
from .news import poll_loop
from .tape import Tape
from .universe import fetch_universe

log = logging.getLogger("detective")


# ---------------------------------------------------------------- run
async def run(cfg: Config):
    db = DB(cfg.db_path)
    tape = Tape(db)
    matcher = Matcher(cfg)
    ready = asyncio.Event()
    sem = asyncio.Semaphore(4)
    tasks = set()

    async def universe_loop():
        async with httpx.AsyncClient(timeout=30) as client:
            while True:
                try:
                    markets = await fetch_universe(cfg, client)
                    t = now_ms()
                    for m in markets:
                        db.execute(
                            "INSERT INTO markets VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(market_id) DO UPDATE SET "
                            "volume_24h=excluded.volume_24h, last_seen_ms=excluded.last_seen_ms",
                            (m["market_id"], m["question"], m["event_title"], m["slug"], m["token_yes"],
                             m["volume_24h"], t, t))
                    db.commit()
                    tape.set_tokens(m["token_yes"] for m in markets)
                    matcher.set_markets(markets)
                    ready.set()
                except Exception as e:
                    log.warning("universe refresh failed: %r", e)
                await asyncio.sleep(cfg.universe_refresh_s)

    async def handle(h):
        async with sem:
            status, matches, model_ms, err = await matcher.match(h)
        db.execute("UPDATE headlines SET status=?, model_ms=?, n_markets_offered=?, error=? WHERE guid=?",
                   (status, model_ms, len(matcher.markets), err, h["guid"]))
        for m in matches:
            db.execute("INSERT OR IGNORE INTO matches VALUES (?,?,?,?,?,?)",
                       (h["guid"], m["market_id"], m["token"], m["yes_direction"], m["confidence"], m["reason"]))
            log.info("  -> %s [%s %.2f] %s", matcher.markets[m["market_id"]]["question"],
                     m["yes_direction"], m["confidence"], m["reason"])
        if err:
            log.warning("match error for %r: %s", h["title"], err)
        db.commit()

    def on_new(h):
        t = asyncio.create_task(handle(h))
        tasks.add(t)
        t.add_done_callback(tasks.discard)

    async def flush_loop():
        while True:
            await asyncio.sleep(1)
            tape.flush()
            db.commit()

    async def analysis_loop():
        while True:
            await asyncio.sleep(30)
            cutoff = now_ms() - (cfg.post_window_s + 10) * 1000
            rows = db.execute(
                "SELECT m.guid, m.market_id, m.token, m.yes_direction, h.pub_ms, h.recv_ms, h.model_ms "
                "FROM matches m JOIN headlines h USING (guid) "
                "LEFT JOIN results r ON r.guid=m.guid AND r.market_id=m.market_id "
                "WHERE r.guid IS NULL AND h.recv_ms < ?", (cutoff,)).fetchall()
            for row in rows:
                pub = row["pub_ms"] or row["recv_ms"]
                start = min(pub, row["recv_ms"]) - cfg.pre_window_s * 1000
                end = row["recv_ms"] + cfg.post_window_s * 1000
                series = db.quote_series(row["token"], start, end)
                r = analyse(series, pub, row["recv_ms"], pre_s=cfg.pre_window_s, post_s=cfg.post_window_s,
                            min_move=cfg.min_move, act_ms=(row["model_ms"] or 0) + cfg.reaction_ms,
                            predicted=row["yes_direction"])
                db.execute(
                    "INSERT OR REPLACE INTO results VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (row["guid"], row["market_id"], now_ms(), r.status, r.pre_mid, r.mid_at_pub, r.mid_at_recv,
                     r.post_mid, r.move, int(r.moved), r.frac_at_pub, r.frac_at_recv, r.lag_start_ms,
                     r.lag50_ms, r.lag90_ms, r.entry_px, r.capture_oracle, r.capture_model,
                     None if r.direction_correct is None else int(r.direction_correct)))
                if r.moved:
                    log.info("RESULT move %+.3f, %.0f%% priced at receipt, lag50 %ss: %s", r.move,
                             100 * (r.frac_at_recv or 0), (r.lag50_ms or 0) / 1000, row["guid"])
            db.commit()

    async def housekeeping_loop():
        while True:
            await asyncio.sleep(60)
            n_q = db.execute("SELECT COUNT(*) FROM quotes WHERE ts_local > ?", (now_ms() - 60_000,)).fetchone()[0]
            log.info("heartbeat: ws=%s tokens=%d quotes/min=%d msgs=%d", tape.connected, len(tape.tokens),
                     n_q, tape.msgs)
            if int(time.time()) % 86400 < 60:
                db.execute("DELETE FROM quotes WHERE ts_local < ?",
                           (now_ms() - cfg.quote_retention_days * 86_400_000,))
                db.commit()

    log.info("starting news detective (model %s, poll %.1fs)", cfg.model, cfg.poll_seconds)
    bg = [asyncio.create_task(c()) for c in (universe_loop, flush_loop, analysis_loop, housekeeping_loop)]
    bg.append(asyncio.create_task(tape.run()))
    await ready.wait()
    await asyncio.gather(poll_loop(cfg, db, on_new), *bg)


# ---------------------------------------------------------------- report
def pct(xs, p):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def fmt(x, unit="", scale=1.0, nd=1):
    return "—" if x is None else f"{x * scale:.{nd}f}{unit}"


def table(headers, rows):
    w = [max(len(str(h)), *(len(str(r[i])) for r in rows)) if rows else len(str(h)) for i, h in enumerate(headers)]
    line = lambda cells: "| " + " | ".join(str(c).ljust(w[i]) for i, c in enumerate(cells)) + " |"
    print(line(headers))
    print("|" + "|".join("-" * (x + 2) for x in w) + "|")
    for r in rows:
        print(line(r))
    print()


def report(cfg: Config, since_h: float, min_conf: float, detail: int):
    db = DB(cfg.db_path)
    since = now_ms() - int(since_h * 3_600_000) if since_h else 0
    q = lambda sql, p=(): db.execute(sql, p).fetchall()

    live = q("SELECT status, COUNT(*) n FROM headlines WHERE status!='backlog' AND recv_ms>=? GROUP BY status", (since,))
    counts = {r["status"]: r["n"] for r in live}
    feed = q("SELECT recv_ms - pub_ms d FROM headlines WHERE status!='backlog' AND pub_ms IS NOT NULL AND recv_ms>=?", (since,))
    model = q("SELECT model_ms FROM headlines WHERE model_ms IS NOT NULL AND recv_ms>=?", (since,))
    rows = q("SELECT r.*, m.confidence, m.yes_direction, h.title, h.recv_ms, h.pub_ms, k.question "
             "FROM results r JOIN matches m USING (guid, market_id) JOIN headlines h USING (guid) "
             "LEFT JOIN markets k USING (market_id) "
             "WHERE r.status='ok' AND m.confidence>=? AND h.recv_ms>=? ORDER BY h.recv_ms", (min_conf, since))
    moved = [r for r in rows if r["moved"]]

    print(f"\nNEWS DETECTIVE — {'last %gh' % since_h if since_h else 'all time'}, confidence ≥ {min_conf}\n")
    table(["Headlines (live)", "Matched", "No match", "Errors/refused", "Pairs analysed", f"Pairs moved ≥{cfg.min_move*100:g}c"],
          [[sum(counts.values()), counts.get("matched", 0), counts.get("no_match", 0),
            counts.get("error", 0) + counts.get("refused", 0), len(rows), len(moved)]])

    def stat_row(name, xs, unit="", scale=1.0, nd=1):
        return [name, fmt(pct(xs, .25), unit, scale, nd), fmt(pct(xs, .5), unit, scale, nd),
                fmt(pct(xs, .75), unit, scale, nd), sum(1 for x in xs if x is not None)]

    print("Timing (negative lag = market moved before we got the headline)\n")
    table(["Measure", "p25", "median", "p75", "n"], [
        stat_row("FJ publish → our receipt", [r["d"] for r in feed], "s", 1 / 1000),
        stat_row("Haiku matching time", [r["model_ms"] for r in model], "s", 1 / 1000, 2),
        stat_row("First 25% of move vs receipt", [r["lag_start_ms"] for r in moved], "s", 1 / 1000),
        stat_row("50% of move vs receipt", [r["lag50_ms"] for r in moved], "s", 1 / 1000),
        stat_row("90% of move vs receipt", [r["lag90_ms"] for r in moved], "s", 1 / 1000),
        stat_row("50% of move vs FJ publish", [r["lag50_ms"] + r["recv_ms"] - r["pub_ms"] for r in moved
                                               if r["lag50_ms"] is not None and r["pub_ms"]], "s", 1 / 1000),
        stat_row("Share of move done at FJ publish", [r["frac_at_pub"] for r in moved], "%", 100, 0),
        stat_row("Share of move done at our receipt", [r["frac_at_recv"] for r in moved], "%", 100, 0),
    ])

    print(f"Money left on the table (cents per share: cross the spread {cfg.reaction_ms}ms after Haiku answers, "
          f"mark at the mid {cfg.post_window_s / 60:g} min after receipt)\n")
    dir_known = [r for r in moved if r["direction_correct"] is not None]
    table(["Measure", "p25", "median", "p75", "n"], [
        stat_row("Moved pairs, right direction (ceiling)", [r["capture_oracle"] for r in moved], "c", 100),
        stat_row("Moved pairs, Haiku's direction", [r["capture_model"] for r in moved], "c", 100),
        stat_row("All pairs, Haiku's direction", [r["capture_model"] for r in rows], "c", 100),
    ])
    if dir_known:
        print(f"Haiku direction hit rate on moved pairs: {sum(r['direction_correct'] for r in dir_known)}"
              f"/{len(dir_known)}\n")

    # Base rate: how often does a watched market move this much in a random window of the same length?
    span = q("SELECT tid, MIN(ts_local) a, MAX(ts_local) b FROM quotes GROUP BY tid")
    win = (cfg.pre_window_s + cfg.post_window_s) * 1000
    span = [s for s in span if s["b"] - s["a"] > win * 2]
    if span:
        rnd, hits, n = random.Random(1), 0, 0
        for _ in range(400):
            s = rnd.choice(span)
            t = rnd.randint(s["a"] + cfg.pre_window_s * 1000, s["b"] - cfg.post_window_s * 1000)
            series = db.quote_series(None, t - cfg.pre_window_s * 1000, t + cfg.post_window_s * 1000, tid=s["tid"])
            r = analyse(series, t, t, pre_s=cfg.pre_window_s, post_s=cfg.post_window_s,
                        min_move=cfg.min_move, act_ms=0)
            if r.status == "ok":
                n += 1
                hits += r.moved
        if n:
            share = len(moved) / len(rows) if rows else 0
            print(f"Base rate: {hits}/{n} random windows moved ≥{cfg.min_move*100:g}c ({100*hits/n:.0f}%), "
                  f"vs {100*share:.0f}% of news-matched pairs. If those are close, the matches are noise.\n")

    if detail and rows:
        print(f"Last {detail} analysed pairs\n")
        out = []
        for r in rows[-detail:]:
            out.append([time.strftime("%m-%d %H:%M", time.gmtime(r["recv_ms"] / 1000)), r["title"][:50],
                        (r["question"] or r["market_id"])[:45], r["yes_direction"], fmt(r["move"], "c", 100),
                        fmt(r["frac_at_recv"], "%", 100, 0) if r["moved"] else "",
                        fmt(r["lag50_ms"], "s", 1 / 1000) if r["moved"] else "",
                        fmt(r["capture_model"], "c", 100)])
        table(["When (UTC)", "Headline", "Market", "Call", "Move", "Done@rx", "Lag50", "Haiku P&L"], out)


def main(argv=None):
    p = argparse.ArgumentParser(prog="news_detective")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="watch the feed and the markets")
    rp = sub.add_parser("report", help="summarise what has been measured")
    rp.add_argument("--hours", type=float, default=0, help="only the last N hours (default: all)")
    rp.add_argument("--min-confidence", type=float, default=None)
    rp.add_argument("--detail", type=int, default=25, help="rows of per-headline detail")
    a = p.parse_args(argv)
    cfg = Config()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", stream=sys.stdout)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if a.cmd == "run":
        asyncio.run(run(cfg))
    else:
        report(cfg, a.hours, cfg.min_confidence if a.min_confidence is None else a.min_confidence, a.detail)


if __name__ == "__main__":
    main()
