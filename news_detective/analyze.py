"""Lag maths. Pure functions over a quote series [(ts_ms, bid, ask), ...] sorted by ts."""
from dataclasses import dataclass
from typing import Optional


def mid(bid, ask):
    if bid is None or ask is None or bid <= 0 or ask >= 1 or ask < bid:
        return None
    return (bid + ask) / 2


def as_of(series, t):
    """Last (bid, ask) at or before t, or None."""
    best = None
    for ts, bid, ask in series:
        if ts > t:
            break
        best = (bid, ask)
    return best


def mid_as_of(series, t):
    q = as_of(series, t)
    return mid(*q) if q else None


@dataclass
class Result:
    status: str                      # ok | no_tape
    pre_mid: Optional[float] = None
    mid_at_pub: Optional[float] = None
    mid_at_recv: Optional[float] = None
    post_mid: Optional[float] = None
    move: Optional[float] = None
    moved: bool = False
    frac_at_pub: Optional[float] = None    # share of the move already done when FJ published
    frac_at_recv: Optional[float] = None   # share of the move already done when we received it
    lag_start_ms: Optional[int] = None     # first 25% of the move, relative to our receipt
    lag50_ms: Optional[int] = None
    lag90_ms: Optional[int] = None
    entry_px: Optional[float] = None       # price we could have crossed at after reacting
    capture_oracle: Optional[float] = None  # post_mid vs entry, trading the direction that actually happened
    capture_model: Optional[float] = None   # same, trading the model's predicted direction (0 if unclear)
    direction_correct: Optional[bool] = None


def _first_cross(series, t_from, t_to, base, sign, level):
    for ts, bid, ask in series:
        if ts < t_from or ts > t_to:
            continue
        m = mid(bid, ask)
        if m is not None and (m - base) * sign >= level - 1e-9:
            return ts
    return None


def analyse(series, pub_ms, recv_ms, *, pre_s, post_s, min_move, act_ms, predicted=None):
    """predicted: 'up' | 'down' | 'unclear' | None — the model's call on YES."""
    t_ref = min(pub_ms, recv_ms)
    t_pre = t_ref - pre_s * 1000
    t_post = recv_ms + post_s * 1000
    pre_mid = mid_as_of(series, t_pre)
    post_mid = mid_as_of(series, t_post)
    if pre_mid is None or post_mid is None:
        return Result(status="no_tape")

    r = Result(status="ok", pre_mid=pre_mid, post_mid=post_mid,
               mid_at_pub=mid_as_of(series, pub_ms), mid_at_recv=mid_as_of(series, recv_ms))
    r.move = round(post_mid - pre_mid, 6)
    r.moved = abs(r.move) >= min_move - 1e-9
    sign = 1 if r.move >= 0 else -1

    if r.moved:
        if r.mid_at_pub is not None:
            r.frac_at_pub = round((r.mid_at_pub - pre_mid) / r.move, 6)
        if r.mid_at_recv is not None:
            r.frac_at_recv = round((r.mid_at_recv - pre_mid) / r.move, 6)
        size = abs(r.move)
        for attr, frac in (("lag_start_ms", 0.25), ("lag50_ms", 0.5), ("lag90_ms", 0.9)):
            ts = _first_cross(series, t_pre, t_post, pre_mid, sign, frac * size)
            setattr(r, attr, None if ts is None else ts - recv_ms)

    q = as_of(series, recv_ms + act_ms)
    if q:
        bid, ask = q
        # Oracle: buy YES at the ask if it went up, sell YES at the bid if it went down.
        r.entry_px = ask if sign > 0 else bid
        r.capture_oracle = round((post_mid - r.entry_px) * sign, 6)
        if predicted in ("up", "down"):
            psign = 1 if predicted == "up" else -1
            px = ask if psign > 0 else bid
            r.capture_model = round((post_mid - px) * psign, 6)
        else:
            r.capture_model = 0.0
    if r.moved and predicted in ("up", "down"):
        r.direction_correct = (predicted == "up") == (sign > 0)
    return r
