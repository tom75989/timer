import os
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS markets (
    market_id TEXT PRIMARY KEY, question TEXT, event_title TEXT, slug TEXT,
    token_yes TEXT, volume_24h REAL, first_seen_ms INTEGER, last_seen_ms INTEGER);
CREATE TABLE IF NOT EXISTS tokens (tid INTEGER PRIMARY KEY, token TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS quotes (
    tid INTEGER, ts_local INTEGER, ts_server INTEGER, bid REAL, ask REAL);
CREATE INDEX IF NOT EXISTS quotes_tid_ts ON quotes(tid, ts_local);
CREATE TABLE IF NOT EXISTS trades (
    tid INTEGER, ts_local INTEGER, ts_server INTEGER, price REAL, size REAL, side TEXT);
CREATE INDEX IF NOT EXISTS trades_tid_ts ON trades(tid, ts_local);
CREATE TABLE IF NOT EXISTS headlines (
    guid TEXT PRIMARY KEY, title TEXT, pub_ms INTEGER, recv_ms INTEGER,
    status TEXT,            -- backlog | pending | matched | no_match | refused | error
    model_ms INTEGER, n_markets_offered INTEGER, error TEXT);
CREATE TABLE IF NOT EXISTS matches (
    guid TEXT, market_id TEXT, token TEXT, yes_direction TEXT, confidence REAL, reason TEXT,
    PRIMARY KEY (guid, market_id));
CREATE TABLE IF NOT EXISTS results (
    guid TEXT, market_id TEXT, computed_ms INTEGER, status TEXT,
    pre_mid REAL, mid_at_pub REAL, mid_at_recv REAL, post_mid REAL, move REAL, moved INTEGER,
    frac_at_pub REAL, frac_at_recv REAL,
    lag_start_ms INTEGER, lag50_ms INTEGER, lag90_ms INTEGER,
    entry_px REAL, capture_oracle REAL, capture_model REAL, direction_correct INTEGER,
    PRIMARY KEY (guid, market_id));
"""


def now_ms() -> int:
    return int(time.time() * 1000)


class DB:
    def __init__(self, path: str):
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()
        self._tids = {r[1]: r[0] for r in self.conn.execute("SELECT tid, token FROM tokens")}

    def tid(self, token: str) -> int:
        """Small integer key for a token id, so tape rows stay compact."""
        t = self._tids.get(token)
        if t is None:
            t = self.conn.execute("INSERT INTO tokens (token) VALUES (?)", (token,)).lastrowid
            self._tids[token] = t
        return t

    def execute(self, sql, params=()):
        return self.conn.execute(sql, params)

    def executemany(self, sql, rows):
        return self.conn.executemany(sql, rows)

    def commit(self):
        self.conn.commit()

    # ---- tape lookups -------------------------------------------------
    def quote_series(self, token: str, start_ms: int, end_ms: int, tid: int = None):
        """Quotes in [start, end], led by the last quote before start (the as-of value at start)."""
        tid = tid if tid is not None else self._tids.get(token)
        if tid is None:
            return []
        prev = self.execute(
            "SELECT ts_local, bid, ask FROM quotes WHERE tid=? AND ts_local<? "
            "ORDER BY ts_local DESC LIMIT 1", (tid, start_ms)).fetchone()
        rows = self.execute(
            "SELECT ts_local, bid, ask FROM quotes WHERE tid=? AND ts_local BETWEEN ? AND ? "
            "ORDER BY ts_local", (tid, start_ms, end_ms)).fetchall()
        out = [tuple(prev)] if prev else []
        out.extend(tuple(r) for r in rows)
        return out
