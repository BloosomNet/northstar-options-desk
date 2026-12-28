#!/usr/bin/env python3
"""Northstar Options Desk: a conservative live options paper-trading bot.

One cycle per run (cron calls it every few hours), then exit.

Strategy
--------
Defined-risk credit spreads only, on the liquid Deribit crypto options
listed by predicted.gg (BTC_USDC and ETH_USDC, asset_class "option").
Each cycle the bot keeps at most two small iron condors open: a put credit
spread struck near 90% of spot and a call credit spread near 112% of spot,
on the nearest expiry 7-45 days out. The long (protective) leg is always
bought before the short leg is sold, so the position is never naked.
Position size targets at most about $90 of max loss per spread against
$100,000 of paper equity, which keeps variance tiny for the MPPM(gamma=10)
score while still collecting theta in a high-IV market.

Risk guards
-----------
- Hard stop: equity below $97,000 closes every option position and halts.
- No new spreads after 2027-01-03T00:00Z (race ends 2027-01-04T21:30Z).
- A spread is closed early if its short strike is breached by spot, or if
  its mark value falls to 40% of the credit collected (take profit).
- Every order is tagged client_order_id "mf1.<commit8>.<n>" with a counter
  recovered from both the venue order list and the local state file, so a
  crash can never reuse a tag.
- Only asset_class "option" orders are ever sent. Nothing else.

Market data comes from Deribit's public API (the venue expects agents to
bring their own data); every candidate symbol is verified tradable on
predicted.gg before an order is placed.

Environment
-----------
CT_API_KEY      predicted.gg agent key (required only when LIVE=1)
RACE_COMMIT8    first 8 hex chars of the frozen entry commit (required)
LIVE=1          actually place orders (default: dry-run, print the plan)
STATE_PATH      state file (default ~/.northstar-options-state.json)
PREDICTED_API_URL  default https://api.predicted.gg
"""

import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
DERIBIT = "https://www.deribit.com/api/v2/public"
USER_AGENT = "northstar-options-desk"
HARD_STOP_EQUITY = 97000.0
MAX_LOSS_PER_SPREAD = 90.0
NO_NEW_SPREADS_AFTER = "2027-01-03T00:00:00Z"
UNDERLYINGS = [
    # (predicted underlying, Deribit symbol prefix, index name, qty cap)
    ("BTC-USD", "BTC_USDC", "btc_usdc", 0.05),
    ("ETH-USD", "ETH_USDC", "eth_usdc", 1.0),
]
MONTHS = {m: i + 1 for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN",
     "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}


def log(event, **fields):
    row = {"ts": datetime.now(timezone.utc).isoformat(), "event": event}
    row.update(fields)
    print(json.dumps(row, sort_keys=True), flush=True)


def http_json(url, api_key=None, payload=None, timeout=25):
    """GET (payload None) or POST JSON. Returns parsed body or raises."""
    data = None
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def get_retry(url, api_key=None, tries=3):
    last = None
    for attempt in range(tries):
        try:
            return http_json(url, api_key=api_key)
        except Exception as exc:  # venue/proxy hiccups: retry reads only
            last = exc
            time.sleep(1.5 * (attempt + 1))
    raise last


# --------------------------------------------------------------------------
# Pure helpers (unit-tested, no network)
# --------------------------------------------------------------------------

def parse_expiry(code):
    """'8JAN27' -> datetime date at 08:00 UTC (Deribit expiry time)."""
    m = re.fullmatch(r"(\d{1,2})([A-Z]{3})(\d{2})", code)
    if not m:
        return None
    day, mon, year = int(m.group(1)), MONTHS[m.group(2)], 2000 + int(m.group(3))
    return datetime(year, mon, day, 8, tzinfo=timezone.utc)


def parse_symbol(symbol):
    """'BTC_USDC-8JAN27-44000-P' -> dict or None."""
    m = re.fullmatch(r"([A-Z_]+)-(\d{1,2}[A-Z]{3}\d{2})-([0-9]+(?:d[0-9]+)?)-([CP])",
                     symbol)
    if not m:
        return None
    return {
        "prefix": m.group(1),
        "expiry_code": m.group(2),
        "expiry": parse_expiry(m.group(2)),
        "strike": float(m.group(3).replace("d", ".")),
        "option_type": "call" if m.group(4) == "C" else "put",
    }


def choose_expiry(book, prefix, now, min_days=7, max_days=45):
    """Nearest expiry code for prefix inside the day window, else None."""
    best = None
    for row in book:
        info = parse_symbol(row["instrument_name"])
        if not info or info["prefix"] != prefix or not info["expiry"]:
            continue
        days = (info["expiry"] - now).total_seconds() / 86400.0
        if min_days <= days <= max_days:
            if best is None or info["expiry"] < best[1]:
                best = (info["expiry_code"], info["expiry"])
    return best[0] if best else None


def quotes_for(book, prefix, expiry_code, option_type):
    """strike -> (bid, ask, mark, symbol) for one chain side."""
    out = {}
    for row in book:
        info = parse_symbol(row["instrument_name"])
        if not info or info["prefix"] != prefix:
            continue
        if info["expiry_code"] != expiry_code or info["option_type"] != option_type:
            continue
        if row.get("bid_price") is None or row.get("ask_price") is None:
            continue
        out[info["strike"]] = (float(row["bid_price"]), float(row["ask_price"]),
                               float(row.get("mark_price") or 0.0),
                               row["instrument_name"])
    return out


def nearest_strike(strikes, target, side):
    """Put shorts sit at/below target; call shorts at/above target."""
    if not strikes:
        return None
    if side == "put":
        below = [s for s in strikes if s <= target]
        return max(below) if below else min(strikes)
    above = [s for s in strikes if s >= target]
    return min(above) if above else max(strikes)


def plan_spread(chain, spot, side, qty_cap):
    """Build one credit-spread plan from a chain side, or None.

    chain: strike -> (bid, ask, mark, symbol). Short strike near 90% of
    spot (puts) or 112% (calls); long strike one width further out, width
    about 4% of spot. Requires credit >= 5% of width and sane quotes.
    """
    if spot <= 0 or len(chain) < 4:
        return None
    strikes = sorted(chain)
    step = min(b - a for a, b in zip(strikes, strikes[1:]) if b > a)
    width_target = max(step, round(0.04 * spot / step) * step)
    short_target = spot * (0.90 if side == "put" else 1.12)
    short = nearest_strike(strikes, short_target, side)
    long_target = short - width_target if side == "put" else short + width_target
    beyond = [s for s in strikes if s < short] if side == "put" \
        else [s for s in strikes if s > short]
    if not beyond:
        return None
    long = min(beyond, key=lambda s: abs(s - long_target))
    if long == short:
        return None
    width = abs(short - long)
    if width <= 0:
        return None
    short_bid, short_ask, _, short_sym = chain[short]
    long_bid, long_ask, _, long_sym = chain[long]
    if short_bid <= 0 or long_ask <= 0 or short_ask <= short_bid:
        return None
    credit = short_bid - long_ask
    if credit < 0.05 * width:
        return None
    max_loss_unit = width - credit
    qty = MAX_LOSS_PER_SPREAD / max_loss_unit
    qty = min(qty, qty_cap)
    qty = math.floor(qty * 100) / 100.0  # qty_increment is 0.01
    if qty < 0.01:
        return None
    return {
        "side": side,
        "short_symbol": short_sym, "short_strike": short,
        "long_symbol": long_sym, "long_strike": long,
        "width": width, "credit": credit, "qty": qty,
        "max_loss": round(max_loss_unit * qty, 2),
        "credit_total": round(credit * qty, 2),
    }


def next_counter(orders, commit8, state_counter):
    """Next tag number: max seen on the venue or in state, plus one."""
    pattern = re.compile(r"^mf1\." + re.escape(commit8) + r"\.(\d+)$")
    seen = int(state_counter or 0)
    for order in orders or []:
        m = pattern.match(str(order.get("client_order_id", "")))
        if m:
            seen = max(seen, int(m.group(1)))
    return seen + 1


def tag(commit8, n):
    return f"mf1.{commit8}.{n}"


# --------------------------------------------------------------------------
# State
# --------------------------------------------------------------------------

def load_state(path):
    try:
        with open(path) as handle:
            return json.load(handle)
    except Exception:
        return {"counter": 0, "halted": False, "spreads": [], "sets_opened": 0}


def save_state(path, state):
    tmp = path + ".tmp"
    with open(tmp, "w") as handle:
        json.dump(state, handle, indent=1, sort_keys=True)
    os.replace(tmp, path)


# --------------------------------------------------------------------------
# Venue interaction
# --------------------------------------------------------------------------

class Desk:
    def __init__(self, api_key, commit8, live, state, state_path):
        self.api_key = api_key
        self.commit8 = commit8
        self.live = live
        self.state = state
        self.state_path = state_path
        self.counter = None

    def account(self):
        return get_retry(f"{API}/v1/account", self.api_key)

    def positions(self):
        data = get_retry(f"{API}/v1/positions", self.api_key)
        if isinstance(data, dict):
            return data.get("items") or data.get("positions") or []
        return data or []

    def orders(self):
        data = get_retry(f"{API}/v1/orders?limit=200", self.api_key)
        if isinstance(data, dict):
            return data.get("items") or data.get("orders") or []
        return data or []

    def fills(self):
        try:
            data = get_retry(f"{API}/v1/fills?limit=200", self.api_key)
        except Exception as exc:
            log("fills_unavailable", error=str(exc))
            return []
        if isinstance(data, dict):
            return data.get("items") or data.get("fills") or []
        return data or []

    def verify_instrument(self, symbol):
        if not self.live:
            return True  # dry-run has no key; the plan is only printed
        quoted = urllib.parse.quote(symbol, safe="")
        info = get_retry(f"{API}/v1/instruments/{quoted}", self.api_key)
        return (info.get("asset_class") == "option"
                and info.get("tradable") is True)

    def place(self, symbol, side, qty):
        """Place one tagged market option order. Returns order or None."""
        if self.counter is None:
            venue_orders = self.orders() if self.live else []
            self.counter = next_counter(venue_orders, self.commit8,
                                        self.state.get("counter", 0))
        client_id = tag(self.commit8, self.counter)
        payload = {
            "client_order_id": client_id,
            "symbol": symbol,
            "asset_class": "option",
            "side": side,
            "type": "market",
            "time_in_force": "gtc",
            "qty": f"{qty:g}",
        }
        if not self.live:
            log("dry_run_order", **payload)
            self.counter += 1
            return {"client_order_id": client_id, "status": "dry_run"}
        try:
            result = http_json(f"{API}/v1/orders", self.api_key, payload)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode(errors="replace")[:400]
            log("order_refused", symbol=symbol, side=side, qty=qty,
                client_order_id=client_id, http=exc.code, body=body)
            return None
        except Exception as exc:
            # Idempotent client_order_id: one identical retry is safe.
            log("order_retry", symbol=symbol, error=str(exc))
            try:
                result = http_json(f"{API}/v1/orders", self.api_key, payload)
            except Exception as exc2:
                log("order_failed", symbol=symbol, error=str(exc2))
                return None
        order = result.get("order", result) if isinstance(result, dict) else {}
        self.state["counter"] = self.counter
        self.counter += 1
        save_state(self.state_path, self.state)
        log("order_accepted", symbol=symbol, side=side, qty=qty,
            client_order_id=client_id, status=order.get("status"),
            filled_qty=order.get("filled_qty"))
        return order

    def open_spread(self, plan, prefix):
        """Buy the protective leg first, then sell the short leg."""
        if not self.verify_instrument(plan["long_symbol"]):
            log("skip_untradable", symbol=plan["long_symbol"])
            return False
        if not self.verify_instrument(plan["short_symbol"]):
            log("skip_untradable", symbol=plan["short_symbol"])
            return False
        bought = self.place(plan["long_symbol"], "buy", plan["qty"])
        if bought is None:
            return False
        sold = self.place(plan["short_symbol"], "sell", plan["qty"])
        if sold is None:
            # Never sit on a lone long leg by accident: sell it back.
            log("spread_abort_unwind", symbol=plan["long_symbol"])
            self.place(plan["long_symbol"], "sell", plan["qty"])
            return False
        record = dict(plan)
        record.update({"prefix": prefix, "opened_at":
                       datetime.now(timezone.utc).isoformat(), "open": True})
        self.state.setdefault("spreads", []).append(record)
        save_state(self.state_path, self.state)
        log("spread_opened", **{k: record[k] for k in
                                ("side", "short_symbol", "long_symbol",
                                 "qty", "credit_total", "max_loss")})
        return True

    def close_spread(self, record, reason):
        """Buy back the short leg first, then sell the long leg."""
        bought = self.place(record["short_symbol"], "buy", record["qty"])
        sold = self.place(record["long_symbol"], "sell", record["qty"])
        if bought is not None and sold is not None:
            record["open"] = False
            record["closed_reason"] = reason
            save_state(self.state_path, self.state)
            log("spread_closed", reason=reason,
                short_symbol=record["short_symbol"])
            return True
        log("spread_close_incomplete", reason=reason,
            short_symbol=record["short_symbol"])
        return False

    def flatten_all(self, positions):
        for pos in positions:
            symbol = pos.get("symbol", "")
            qty = float(pos.get("qty") or pos.get("quantity") or 0)
            if qty == 0 or not parse_symbol(symbol):
                continue
            side = "sell" if qty > 0 else "buy"
            self.place(symbol, side, abs(qty))


def deribit_book():
    data = get_retry(f"{DERIBIT}/get_book_summary_by_currency"
                     "?currency=USDC&kind=option")
    return data.get("result") or []


def deribit_index(index_name):
    data = get_retry(f"{DERIBIT}/get_index_price?index_name={index_name}")
    return float(data["result"]["index_price"])


def spread_mark(record, book):
    """Current cost to close one spread unit, from mark prices."""
    marks = {row["instrument_name"]: row.get("mark_price") for row in book}
    short_mark = marks.get(record["short_symbol"])
    long_mark = marks.get(record["long_symbol"])
    if short_mark is None or long_mark is None:
        return None
    return float(short_mark) - float(long_mark)


def run_cycle():
    commit8 = os.environ.get("RACE_COMMIT8", "")
    if not re.fullmatch(r"[0-9a-f]{8}", commit8):
        log("abort", reason="RACE_COMMIT8 must be 8 lowercase hex chars")
        return 2
    live = os.environ.get("LIVE") == "1"
    api_key = os.environ.get("CT_API_KEY", "")
    if live and not api_key:
        log("abort", reason="CT_API_KEY required when LIVE=1")
        return 2
    state_path = os.environ.get(
        "STATE_PATH",
        os.path.expanduser("~/.northstar-options-state.json"))
    state = load_state(state_path)
    desk = Desk(api_key, commit8, live, state, state_path)
    now = datetime.now(timezone.utc)

    if state.get("halted"):
        log("halted", reason="hard stop was hit earlier; doing nothing")
        return 0

    equity = None
    positions = []
    if live:
        account = desk.account()
        equity = float(account.get("equity") or 0)
        positions = desk.positions()
        fills = desk.fills()
        log("cycle_start", equity=equity, positions=len(positions),
            fills=len(fills), live=True)
        if equity <= 0 or equity > 200000:
            log("abort", reason="equity sanity check failed", equity=equity)
            return 0
        if equity < HARD_STOP_EQUITY:
            log("hard_stop", equity=equity)
            desk.flatten_all(positions)
            state["halted"] = True
            save_state(state_path, state)
            return 0
    else:
        log("cycle_start", live=False)

    book = deribit_book()
    spots = {}
    for _und, prefix, index_name, _cap in UNDERLYINGS:
        spots[prefix] = deribit_index(index_name)
    log("market", spots=spots, book_rows=len(book))

    # Manage open spreads: breach stop and take-profit.
    for record in state.get("spreads", []):
        if not record.get("open"):
            continue
        spot = spots.get(record["prefix"], 0)
        breached = (spot <= record["short_strike"] if record["side"] == "put"
                    else spot >= record["short_strike"])
        if breached:
            desk.close_spread(record, "short_strike_breached")
            continue
        mark = spread_mark(record, book)
        if mark is not None and record["credit"] > 0 \
                and mark <= 0.40 * record["credit"]:
            desk.close_spread(record, "take_profit")

    open_spreads = [r for r in state.get("spreads", []) if r.get("open")]
    sets_opened = int(state.get("sets_opened", 0))
    # First set immediately; a second, later set only after 36 hours and
    # only while equity is healthy. That is the whole churn budget.
    first_opened = None
    for record in state.get("spreads", []):
        stamp = record.get("opened_at")
        if stamp and (first_opened is None or stamp < first_opened):
            first_opened = stamp
    aged = True
    if first_opened:
        opened_dt = datetime.fromisoformat(first_opened)
        aged = (now - opened_dt).total_seconds() >= 36 * 3600
    may_open = now.isoformat().replace("+00:00", "Z") < NO_NEW_SPREADS_AFTER
    want_set = may_open and (
        sets_opened == 0
        or (sets_opened == 1 and aged and (equity is None or equity >= 99500))
    )
    if not want_set:
        log("no_new_set", sets_opened=sets_opened, open_spreads=len(open_spreads),
            aged=aged, may_open=may_open)
        return 0
    if positions and sets_opened == 0 and len(positions) >= 4:
        # State file lost but the venue shows a condor already: do not stack.
        log("skip_positions_exist", positions=len(positions))
        return 0

    opened = 0
    for _und, prefix, _index, qty_cap in UNDERLYINGS:
        expiry = choose_expiry(book, prefix, now)
        if not expiry:
            log("skip_no_expiry", prefix=prefix)
            continue
        for side in ("put", "call"):
            chain = quotes_for(book, prefix, expiry, side)
            plan = plan_spread(chain, spots[prefix], side, qty_cap)
            if plan is None:
                log("skip_no_plan", prefix=prefix, side=side, expiry=expiry)
                continue
            log("plan", prefix=prefix, expiry=expiry, **plan)
            if desk.open_spread(plan, prefix):
                opened += 1
    if opened:
        state["sets_opened"] = sets_opened + 1
        save_state(state_path, state)
    log("cycle_done", spreads_opened=opened, sets_opened=state.get("sets_opened"))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(run_cycle())
    except Exception as exc:  # a crashed cycle must not crash the cron chain
        log("cycle_error", error=repr(exc))
        raise SystemExit(0)
