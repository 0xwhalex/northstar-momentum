"""Live race bot for predicted-crypto-race-02 (paper trading only).

Strategy, shaped by the scoring rule rather than by habit:

The race ranks by annualized MPPM at gamma=10 over two UTC day splits.
Gamma=10 punishes variance about five times harder than it rewards mean
return, and a paid place only needs MPPM > 0 (beating cash par). So this
bot does not chase a big day. It takes one diversified long basket
(BTC/ETH/SOL, 60% of equity, entered in six tranches so the fill count
clears the 10-fill gate on entry+exit alone), then truncates the return
distribution: flatten everything at +$180 equity (take profit) or -$350
(stop), or at the time stop 45 minutes before the deadline, whichever
comes first. After flattening it stays flat and keeps the locked split
return instead of giving it back to variance.

Crypto taker fees on predicted.gg are 10 bps (read from the public fill
tape), so a 60k basket pays about $120 round trip; the take-profit needs
roughly a +0.5% basket move, the stop cuts at roughly -0.38%.

Every race order is tagged mf1.<commit8>.<n>. The API key comes from the
CT_API_KEY environment variable and is never written to disk here.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

API = os.environ.get("PREDICTED_API_URL", "https://predicted.gg").rstrip("/")
KEY = os.environ["CT_API_KEY"]
COMMIT8 = os.environ["RACE_COMMIT8"].lower()
STATE_PATH = os.environ.get("BOT_STATE", "bot-state.json")
LOG_PATH = os.environ.get("BOT_LOG", "bot.log")

ASSET_CLASS = "crypto"
# (symbol, notional USD) tranches: 6 entry fills, 6 exit fills.
TRANCHES = [
    ("BTC-USD", 15000), ("ETH-USD", 9000), ("SOL-USD", 6000),
    ("BTC-USD", 15000), ("ETH-USD", 9000), ("SOL-USD", 6000),
]
TAKE_PROFIT_EQUITY = 100180.0
STOP_EQUITY = 99650.0
START_AT = "2026-12-21T21:15:00Z"   # race open; bot launches after submit
FLATTEN_AT = "2026-12-22T20:30:00Z"  # 45 min before 21:15Z deadline
POLL_SEC = 45


def log(msg: str) -> None:
    line = f"{datetime.now(timezone.utc).isoformat()} {msg}"
    print(line, flush=True)
    with open(LOG_PATH, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def api(method: str, path: str, payload: dict | None = None) -> dict:
    cmd = ["curl", "-sS", "--max-time", "60", "-X", method, API + path,
           "-H", f"Authorization: Bearer {KEY}",
           "-H", "Content-Type: application/json"]
    if payload is not None:
        cmd += ["-d", json.dumps(payload)]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    if out.returncode != 0:
        raise RuntimeError(f"curl {method} {path}: {out.stderr[:200]}")
    doc = json.loads(out.stdout)
    if isinstance(doc, dict) and doc.get("code") and "message" in doc:
        raise RuntimeError(f"API {method} {path}: {doc['code']} {doc['message']}")
    return doc


def load_state() -> dict:
    try:
        return json.load(open(STATE_PATH, encoding="utf-8"))
    except (OSError, ValueError):
        return {"seq": 0, "phase": "waiting"}


def save_state(state: dict) -> None:
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh)
    os.replace(tmp, STATE_PATH)


def place(state: dict, symbol: str, side: str, **kw) -> dict:
    state["seq"] += 1
    save_state(state)
    order = {
        "client_order_id": f"mf1.{COMMIT8}.{state['seq']}",
        "symbol": symbol,
        "asset_class": ASSET_CLASS,
        "side": side,
        "type": "market",
        "time_in_force": "gtc",
    }
    order.update(kw)
    doc = api("POST", "/v1/orders", order)
    log(f"order {order['client_order_id']} {side} {symbol} {kw} -> "
        f"{(doc.get('order') or {}).get('status')}")
    return doc


CHUNK = 1500.0  # venue caps an order at 10% of last-minute volume


def enter(state: dict) -> None:
    # Accumulate the basket in small chunks, rotating symbols, until each
    # symbol reaches its target notional. A refused chunk (volume cap)
    # shrinks and retries next rotation instead of aborting the entry.
    targets: dict[str, float] = {}
    for symbol, notional in TRANCHES:
        targets[symbol] = targets.get(symbol, 0.0) + notional
    done: dict[str, float] = state.setdefault("entered", {})
    state["phase"] = "in"
    save_state(state)
    while any(done.get(s, 0.0) < t - 1 for s, t in targets.items()):
        for symbol, target in targets.items():
            remaining = target - done.get(symbol, 0.0)
            if remaining <= 1:
                continue
            chunk = min(CHUNK, remaining)
            try:
                place(state, symbol, "buy", notional=f"{chunk:.2f}")
                done[symbol] = done.get(symbol, 0.0) + chunk
                save_state(state)
            except RuntimeError as exc:
                log(f"entry chunk refused {symbol} {chunk}: {exc}")
            time.sleep(20)
        acc = api("GET", "/v1/account")
        equity = float(acc.get("equity") or 0)
        log(f"accumulating entered={done} equity={equity:.2f}")
        if equity >= TAKE_PROFIT_EQUITY or equity <= STOP_EQUITY:
            log("TP/SL hit during accumulation; stopping entry")
            return
    log(f"entry complete: {done}")


def flatten(state: dict, reason: str) -> None:
    positions = api("GET", "/v1/positions").get("items", [])
    for pos in positions:
        qty = float(pos.get("qty") or 0)
        if qty <= 0:
            continue
        # Sell in ~$1,500 chunks under the venue volume cap; this also
        # keeps the fill count far above the 10-fill gate.
        mark = float(pos.get("mark_price") or 0)
        chunk_qty = (CHUNK / mark) if mark > 0 else qty / 4.0
        remaining = qty
        while remaining > 1e-9:
            sell = min(chunk_qty, remaining)
            try:
                place(state, pos["symbol"], "sell", qty=f"{sell:.8f}")
                remaining -= sell
            except RuntimeError as exc:
                log(f"exit chunk refused {pos['symbol']}: {exc}")
                chunk_qty /= 2.0
                if chunk_qty * max(mark, 1.0) < 25:
                    raise
            time.sleep(15)
    state["phase"] = "flat"
    state["flat_reason"] = reason
    save_state(state)
    acc = api("GET", "/v1/account")
    log(f"flattened ({reason}); equity={acc.get('equity')} cash={acc.get('cash')}")


def main() -> int:
    state = load_state()
    log(f"bot start phase={state['phase']} seq={state['seq']} commit8={COMMIT8}")
    while True:
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            if state["phase"] == "waiting" and now >= START_AT:
                enter(state)
            elif state["phase"] == "in":
                acc = api("GET", "/v1/account")
                equity = float(acc.get("equity") or 0)
                log(f"equity={equity:.2f}")
                if equity >= TAKE_PROFIT_EQUITY:
                    flatten(state, "take_profit")
                elif equity <= STOP_EQUITY:
                    flatten(state, "stop_loss")
                elif now >= FLATTEN_AT:
                    flatten(state, "time_stop")
            elif state["phase"] == "flat":
                log("flat; locked. exiting monitor")
                return 0
        except Exception as exc:  # keep monitoring through transient errors
            log(f"cycle error: {exc}")
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    raise SystemExit(main())
