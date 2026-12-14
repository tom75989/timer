"""Records best bid/ask (YES token) for every watched market from the Polymarket CLOB websocket."""
import asyncio
import json
import logging

import websockets

from .db import now_ms

WS_URL = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
log = logging.getLogger("tape")


class Tape:
    def __init__(self, db):
        self.db = db
        self.tokens: set = set()
        self.best: dict = {}
        self._resub = asyncio.Event()
        self._quotes, self._trades = [], []
        self.msgs = 0
        self.connected = False

    def set_tokens(self, tokens):
        tokens = set(tokens)
        if tokens != self.tokens:
            self.tokens = tokens
            self._resub.set()

    async def run(self):
        backoff = 1
        while True:
            if not self.tokens:
                await asyncio.sleep(1)
                continue
            try:
                async with websockets.connect(WS_URL, ping_interval=20, max_size=2 ** 25) as ws:
                    self._resub.clear()
                    await ws.send(json.dumps({"assets_ids": sorted(self.tokens), "type": "market"}))
                    log.info("subscribed to %d tokens", len(self.tokens))
                    self.connected, backoff = True, 1
                    pinger = asyncio.create_task(self._ping(ws))
                    try:
                        while not self._resub.is_set():
                            try:
                                raw = await asyncio.wait_for(ws.recv(), 5)
                            except asyncio.TimeoutError:
                                continue
                            self._handle(raw)
                    finally:
                        pinger.cancel()
                        self.connected = False
            except Exception as e:  # reconnect on anything
                self.connected = False
                log.warning("websocket error: %r; reconnecting in %ss", e, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)

    async def _ping(self, ws):
        while True:
            await asyncio.sleep(10)
            await ws.send("PING")

    def _handle(self, raw):
        if raw in ("PONG", "PING"):
            return
        t = now_ms()
        try:
            data = json.loads(raw)
        except ValueError:
            return
        for msg in data if isinstance(data, list) else [data]:
            self.msgs += 1
            et = msg.get("event_type")
            ts_srv = int(msg.get("timestamp") or 0)
            if et == "book" or ("bids" in msg and "asks" in msg):
                tok = msg.get("asset_id")
                bids = [float(x["price"]) for x in msg.get("bids") or []]
                asks = [float(x["price"]) for x in msg.get("asks") or []]
                self._quote(tok, t, ts_srv, max(bids) if bids else None, min(asks) if asks else None)
            elif et == "price_change":
                for pc in msg.get("price_changes") or []:
                    bb, ba = pc.get("best_bid"), pc.get("best_ask")
                    self._quote(pc.get("asset_id"), t, ts_srv,
                                float(bb) if bb not in (None, "") else None,
                                float(ba) if ba not in (None, "") else None)
            elif et == "last_trade_price":
                tok = msg.get("asset_id")
                if tok in self.tokens:
                    self._trades.append((self.db.tid(tok), t, ts_srv, float(msg["price"]),
                                         float(msg.get("size") or 0), msg.get("side")))

    def _quote(self, tok, t, ts_srv, bid, ask):
        if tok not in self.tokens:
            return
        q = (bid, ask)
        if self.best.get(tok) == q:
            return
        self.best[tok] = q
        self._quotes.append((self.db.tid(tok), t, ts_srv, bid, ask))

    def flush(self):
        if self._quotes:
            self.db.executemany("INSERT INTO quotes VALUES (?,?,?,?,?)", self._quotes)
        if self._trades:
            self.db.executemany("INSERT INTO trades VALUES (?,?,?,?,?,?)", self._trades)
        n = len(self._quotes)
        self._quotes, self._trades = [], []
        return n
