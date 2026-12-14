"""Asks Haiku which watched markets a headline could move, and which way for YES."""
import json
import logging
import time

import anthropic

log = logging.getLogger("matcher")

INSTRUCTIONS = """You read a live financial news feed for a Polymarket trader. For each headline, pick the prediction markets from the list below that the headline could plausibly move in the next 30 minutes, and say which way it pushes the probability of YES.

- Only pick a market when the headline bears on how it resolves, directly or through a clear causal link. Most headlines move none of these markets: return an empty list then. Don't stretch.
- yes_direction: "up" if the headline makes YES more likely, "down" if less likely, "unclear" if it matters but the direction is ambiguous.
- confidence: 0 to 1, how sure you are the headline is relevant to that market.
- reason: one short sentence.
- At most 5 markets. Use the market_id exactly as listed.

Markets (market_id | event | question | resolves by):
"""

SCHEMA = {
    "type": "object",
    "properties": {
        "matches": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "market_id": {"type": "string"},
                    "yes_direction": {"type": "string", "enum": ["up", "down", "unclear"]},
                    "confidence": {"type": "number"},
                    "reason": {"type": "string"},
                },
                "required": ["market_id", "yes_direction", "confidence", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["matches"],
    "additionalProperties": False,
}


def market_list_text(markets):
    return "\n".join(
        f"{m['market_id']} | {m['event_title']} | {m['question']} | {m['end_date']}" for m in markets)


class Matcher:
    def __init__(self, cfg):
        self.cfg = cfg
        self.client = anthropic.AsyncAnthropic()
        self.markets = {}
        self._list_text = ""

    def set_markets(self, markets):
        self.markets = {m["market_id"]: m for m in markets}
        self._list_text = INSTRUCTIONS + market_list_text(markets)

    async def match(self, headline):
        """Returns (status, matches, model_ms, error)."""
        if not self.markets:
            return "error", [], 0, "no markets loaded"
        pub = headline.get("pub_ms")
        when = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(pub / 1000)) if pub else "unknown"
        t0 = time.monotonic()
        try:
            resp = await self.client.messages.create(
                model=self.cfg.model,
                max_tokens=2048,
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
                system=[{"type": "text", "text": self._list_text, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": f"Headline published {when}:\n{headline['title']}"}],
            )
        except anthropic.APIStatusError as e:
            return "error", [], int((time.monotonic() - t0) * 1000), f"{e.status_code}: {e.message}"
        except anthropic.APIConnectionError as e:
            return "error", [], int((time.monotonic() - t0) * 1000), f"connection: {e}"
        except Exception as e:  # e.g. no credentials configured
            return "error", [], int((time.monotonic() - t0) * 1000), repr(e)
        model_ms = int((time.monotonic() - t0) * 1000)
        if resp.stop_reason == "refusal":
            return "refused", [], model_ms, None
        if resp.stop_reason == "max_tokens":
            return "error", [], model_ms, "max_tokens"
        text = next((b.text for b in resp.content if b.type == "text"), "")
        try:
            raw = json.loads(text).get("matches", [])
        except ValueError:
            return "error", [], model_ms, "bad json"
        out = []
        for m in raw:
            mk = self.markets.get(str(m.get("market_id")))
            if mk is None:
                continue
            out.append({**m, "market_id": mk["market_id"], "token": mk["token_yes"],
                        "confidence": max(0.0, min(1.0, float(m.get("confidence") or 0)))})
        u = resp.usage
        log.info("model %dms in=%s cache_read=%s out=%s -> %d matches", model_ms, u.input_tokens,
                 u.cache_read_input_tokens, u.output_tokens, len(out))
        return ("matched" if out else "no_match"), out, model_ms, None
