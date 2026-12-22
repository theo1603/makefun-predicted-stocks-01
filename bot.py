#!/usr/bin/env python3
"""Steady Harbor Equities — conservative live bot for predicted-stocks-race-01.

Runs on the entrant's own machine against predicted.gg paper markets.
The race is scored by annualized MPPM(gamma=10), which punishes variance
hard: for an asset with excess return mu and volatility sigma, the
growth-optimal risky fraction is roughly mu / (gamma * sigma^2). With
mu ~ 8%/yr and sigma ~ 16%/yr that is only ~30% of equity in total, so
this bot keeps gross exposure near 30%, caps every symbol at 10% of
equity, diversifies across the starter-verified SPY, AAPL and NVDA symbols, and walks
toward its target weights in small slices instead of jumping in at once
(which also spreads fills across the session). Cash is a position: most
of the account stays uninvested, so a bad session cannot ruin the score.

Prices come from Stooq's free quote CSV (no API key), or from the
REFERENCE_PRICES env var ("SPY=600.1,AAPL=250.2,...") when offline.
predicted.gg itself serves no quotes.

Env:
  CT_API_KEY        predicted.gg agent key (required unless --dry-run)
  RACE_COMMIT8      first 8 hex chars of the submitted commit (required
                    for live orders; orders are tagged mf1.<commit8>.<n>)
  PREDICTED_API_URL API base (default https://api.predicted.gg)
  REFERENCE_PRICES  optional price overrides, "SYM=PRICE,..."
  BOT_STATE         counter/history file (default .bot-state.json)

Usage:
  python3 bot.py --dry-run     # print planned orders, place nothing
  python3 bot.py               # one live rebalance cycle
  python3 bot.py --cycles 12 --sleep 600
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

# symbol -> (target weight of equity, assumed annual vol)
# Only symbols named by the competition/starter as supported stock
# instruments. QQQ/MSFT were dropped: nothing in the kit verifies them,
# and a rejected/unknown symbol would waste tagged orders in-session.
UNIVERSE = {
    "SPY": (0.10, 0.16),
    "AAPL": (0.07, 0.24),
    "NVDA": (0.07, 0.35),
}
GAMMA = 10.0
MAX_SYMBOL_FRAC = 0.10      # hard cap per symbol
MAX_GROSS_FRAC = 0.32       # hard cap on total invested fraction
STEP_FRAC = 0.16            # TWAP-style slice: many small fills per session
MIN_ORDER_USD = 50.0        # ignore only true dust rebalances
API_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")


def kelly_scale() -> float:
    """Shrink targets if the implied MPPM-optimal gross is below them."""
    # mu/(gamma*sigma^2) per symbol, summed as a sanity ceiling.
    ceiling = sum(0.08 / (GAMMA * vol * vol) for _, vol in UNIVERSE.values())
    gross = sum(w for w, _ in UNIVERSE.values())
    return min(1.0, ceiling / gross) if gross else 0.0


def target_weights() -> dict[str, float]:
    scale = kelly_scale()
    weights = {s: min(w * scale, MAX_SYMBOL_FRAC) for s, (w, _) in UNIVERSE.items()}
    gross = sum(weights.values())
    if gross > MAX_GROSS_FRAC:
        weights = {s: w * MAX_GROSS_FRAC / gross for s, w in weights.items()}
    return weights


def fetch_prices(symbols: list[str]) -> dict[str, float]:
    """Reference prices: env overrides first, then Stooq's free CSV."""
    prices: dict[str, float] = {}
    for pair in os.environ.get("REFERENCE_PRICES", "").split(","):
        if "=" in pair:
            sym, val = pair.split("=", 1)
            try:
                price = float(val)
            except ValueError:
                continue
            if math.isfinite(price) and price > 0:
                prices[sym.strip().upper()] = price
    missing = [s for s in symbols if s not in prices]
    if missing:
        query = "+".join(f"{s.lower()}.us" for s in missing)
        url = f"https://stooq.com/q/l/?s={query}&f=sd2t2ohlcv&h&e=csv"
        req = urllib.request.Request(url, headers={"User-Agent": "steady-harbor/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                rows = list(csv.DictReader(io.StringIO(resp.read().decode("utf-8"))))
        except (OSError, UnicodeDecodeError) as exc:
            # Missing prices skip that symbol this cycle; never guess one.
            print(f"price feed unavailable ({exc}); using overrides only", file=sys.stderr)
            return prices
        for row in rows:
            sym = row.get("Symbol", "").upper().removesuffix(".US")
            try:
                close = float(row["Close"])
            except (KeyError, TypeError, ValueError):
                continue
            if sym in missing and close > 0:
                prices[sym] = close
    return prices


def api(method: str, path: str, key: str, payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        API_BASE + path, data=data, method=method,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                 "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"{method} {path} -> HTTP {exc.code}: "
                           f"{exc.read().decode(errors='replace')[:300]}") from exc


def load_state(path: Path) -> dict:
    try:
        state = json.loads(path.read_text())
    except (OSError, ValueError):
        return {"counter": 0}
    if not isinstance(state, dict) or not isinstance(state.get("counter", 0), int):
        return {"counter": 0}
    return state


def save_state(path: Path, state: dict) -> None:
    """Atomically persist state (tmp file + fsync + rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w") as fh:
        fh.write(json.dumps(state, sort_keys=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    tmp.replace(path)


def parse_positions(raw) -> tuple[dict[str, float], dict[str, float]]:
    """Parse GET /v1/positions: {"items": [{symbol, qty, mark_price}]}.

    Tolerates a bare list / "positions" key too, but "items" is the
    shape the starter (and the live API) uses. Returns (qty, marks).
    """
    if isinstance(raw, dict):
        rows = raw.get("items")
        if rows is None:
            rows = raw.get("positions", [])
    else:
        rows = raw
    positions: dict[str, float] = {}
    marks: dict[str, float] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        sym = str(row.get("symbol", "")).strip().upper()
        if not sym:
            continue
        try:
            qty = float(row.get("qty") if row.get("qty") is not None
                        else row.get("quantity") or 0)
        except (TypeError, ValueError):
            continue
        if math.isfinite(qty):
            positions[sym] = qty
        try:
            mark = float(row.get("mark_price") or 0)
        except (TypeError, ValueError):
            mark = 0.0
        if math.isfinite(mark) and mark > 0:
            marks[sym] = mark
    return positions, marks


def build_payload(tag: str, order: dict) -> dict:
    """Wire format per starter: buys by notional USD, sells by qty."""
    payload = {
        "client_order_id": tag,
        "symbol": order["symbol"],
        "asset_class": "stock",
        "side": order["side"],
        "type": "market",
        "time_in_force": "day",
    }
    if order["side"] == "buy":
        payload["notional"] = f"{order['est_usd']:.2f}"
    else:
        payload["qty"] = f"{order['qty']:.6f}"
    return payload


def plan_orders(equity: float, positions: dict[str, float],
                prices: dict[str, float]) -> list[dict]:
    """One slice toward target weights; sells first to free cash."""
    orders = []
    for sym, weight in target_weights().items():
        price = prices.get(sym)
        if not price:
            print(f"skip {sym}: no reference price", file=sys.stderr)
            continue
        held_usd = positions.get(sym, 0.0) * price
        gap_usd = weight * equity - held_usd
        step_usd = gap_usd * STEP_FRAC
        if abs(step_usd) < MIN_ORDER_USD:
            # Still take a final small step if far from target in shares.
            if abs(gap_usd) < MIN_ORDER_USD:
                continue
            step_usd = math.copysign(MIN_ORDER_USD, gap_usd)
        qty = abs(step_usd) / price
        if step_usd < 0:
            # Never sell more than held: no shorts in a gamma=10 race.
            qty = min(qty, max(positions.get(sym, 0.0), 0.0))
        if qty <= 0:
            continue
        orders.append({
            "symbol": sym,
            "side": "buy" if step_usd > 0 else "sell",
            "qty": qty,
            "est_usd": round(abs(step_usd), 2),
            "ref_price": price,
        })
    orders.sort(key=lambda o: 0 if o["side"] == "sell" else 1)
    return orders


def run_cycle(dry_run: bool, state_path: Path) -> int:
    prices = fetch_prices(list(UNIVERSE))
    if dry_run:
        equity = float(os.environ.get("DRY_RUN_EQUITY", "100000"))
        positions: dict[str, float] = {}
        commit8 = os.environ.get("RACE_COMMIT8", "00000000")
        state = load_state(state_path)
    else:
        key = os.environ.get("CT_API_KEY", "").strip()
        commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
        if not key:
            print("CT_API_KEY is required for live trading", file=sys.stderr)
            return 2
        if len(commit8) != 8 or any(c not in "0123456789abcdef" for c in commit8):
            print("RACE_COMMIT8 must be 8 hex chars of the submitted commit", file=sys.stderr)
            return 2
        account = api("GET", "/v1/account", key)
        try:
            equity = float(account.get("equity") or 0)
        except (TypeError, ValueError):
            equity = 0.0
        if not math.isfinite(equity) or equity <= 0:
            print("account equity unavailable or non-positive", file=sys.stderr)
            return 2
        positions, marks = parse_positions(api("GET", "/v1/positions", key))
        # Position mark prices are a last-resort reference, never a guess.
        for sym, mark in marks.items():
            prices.setdefault(sym, mark)
        state = load_state(state_path)
    print(f"equity={equity:.2f} prices={prices} targets={target_weights()}")
    orders = plan_orders(equity, positions, prices)
    if not orders:
        print("no orders this cycle (already near target)")
        return 0
    for order in orders:
        state["counter"] = int(state.get("counter", 0)) + 1
        tag = f"mf1.{commit8}.{state['counter']}"
        payload = build_payload(tag, order)
        if dry_run:
            # Dry runs place nothing and persist nothing, so they do
            # not burn tag numbers the tape will never see.
            print(f"[dry-run] {tag} {payload} est=${order['est_usd']}")
        else:
            # Persist the counter BEFORE the POST: if the process dies
            # after the server accepts, a restart must never reuse
            # this tag number for a different order.
            state["pending_tag"] = tag
            save_state(state_path, state)
            accepted = api("POST", "/v1/orders", key, payload)
            oid = ((accepted.get("order") or {}).get("id")
                   or (accepted.get("receipt") or {}).get("order_id"))
            size = payload.get("notional") or payload.get("qty")
            print(f"placed {tag} {order['side']} {size} {order['symbol']} order={oid}")
            state.pop("pending_tag", None)
            state["last_tag"] = tag
            save_state(state_path, state)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="plan only, place no orders")
    ap.add_argument("--cycles", type=int, default=1)
    ap.add_argument("--sleep", type=int, default=900, help="seconds between cycles")
    args = ap.parse_args()
    state_path = Path(os.environ.get("BOT_STATE", ".bot-state.json"))
    for i in range(max(1, args.cycles)):
        rc = run_cycle(args.dry_run, state_path)
        if rc:
            return rc
        if i + 1 < args.cycles:
            time.sleep(args.sleep)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
