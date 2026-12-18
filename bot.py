"""Daily trading bot for Alpaca.

Run near the market close. It:
  1. checks the kill switch, the market clock and today's loss limit
  2. downloads prices and asks each strategy for target weights
  3. compares targets with current positions
  4. sells first (all sub-accounts), then buys, within your risk limits
  5. logs everything to logs/bot.log and logs/trades.csv

Sub-accounts (SLEEVES in .env): several strategies can share one Alpaca
account, each with its own starting dollars. Every order is tagged with its
strategy name, and each sub-account's cash and shares are rebuilt from its
own tagged fills, so two strategies can even hold the same symbol.

Risk limits per sub-account (risk.py): drawdown throttle and kill, sells-only
on a bad day, no buys on stale data, kill switch. After each run it writes a
brief to reports/latest-brief.md (report.py) and, weekly, re-runs validate.py.

Usage:
  python bot.py --dry-run          # show the plan, place no orders
  python bot.py                    # trade (paper account by default)
  python bot.py --force --dry-run  # ignore the market-hours window (for testing)
  python bot.py --status           # kill switch, sub-account values, latest brief
  python bot.py --kill "reason"    # kill switch ON for everything (--sleeve NAME for one)
  python bot.py --resume           # kill switch OFF (--sleeve NAME for one)
"""
import argparse
import csv
import logging
import math
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from alpaca.common.enums import Sort
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide, QueryOrderStatus, TimeInForce
from alpaca.trading.requests import GetOrdersRequest, MarketOrderRequest

import config
import report
import risk
from data import recent_closes
from strategies import STRATEGIES

LOG_DIR = Path(__file__).parent / "logs"
LOG_DIR.mkdir(exist_ok=True)
TRADES_CSV = LOG_DIR / "trades.csv"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.FileHandler(LOG_DIR / "bot.log"), logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("bot")


RETRY_DELAYS = (3, 10, 30)  # seconds between attempts for temporary API errors
TRANSIENT_STATUS = {429, 500, 502, 503, 504}


def is_transient(exc: Exception) -> bool:
    """True for errors worth retrying: Alpaca 5xx / rate limits, timeouts, dropped connections."""
    status = getattr(exc, "status_code", None)
    if status in TRANSIENT_STATUS:
        return True
    try:
        import requests
        if isinstance(exc, (requests.exceptions.ConnectionError, requests.exceptions.Timeout)):
            return True
    except ImportError:
        pass
    return "internal server error" in str(exc).lower()


def with_retry(fn, label: str, delays=RETRY_DELAYS):
    """Call fn(); on a temporary error wait and try again. Read-only calls only:
    never wrap order submission (a retry could place a duplicate order)."""
    for attempt, delay in enumerate((*delays, None), start=1):
        try:
            return fn()
        except Exception as exc:
            if delay is None or not is_transient(exc):
                raise
            log.warning("%s: temporary error (attempt %d of %d): %s. Retrying in %ds.",
                        label, attempt, len(delays) + 1, exc, delay)
            time.sleep(delay)


def record_trade(row: dict) -> None:
    new_file = not TRADES_CSV.exists()
    with TRADES_CSV.open("a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(row))
        if new_file:
            writer.writeheader()
        writer.writerow(row)


def plan_orders(targets: dict, positions: dict, prices: dict, budget: float, universe: list) -> list:
    """Turn target weights into a list of (symbol, side, dollars) orders.

    Only symbols in the strategy's universe are touched, so anything you
    bought by hand outside the strategy is left alone.
    """
    orders = []
    band_usd = budget * config.REBALANCE_BAND
    for sym in universe:
        target_usd = budget * targets.get(sym, 0.0)
        current_usd = positions.get(sym, 0.0)
        diff = target_usd - current_usd
        if target_usd == 0 and current_usd > 0:
            orders.append((sym, "sell_all", current_usd))
        elif abs(diff) >= max(config.MIN_TRADE_USD, band_usd):
            orders.append((sym, "buy" if diff > 0 else "sell", abs(diff)))
    # Sells first so their cash is available for buys.
    orders.sort(key=lambda o: 0 if o[1].startswith("sell") else 1)
    return orders


# ---------------------------------------------------------------------------
# Sub-account bookkeeping
# ---------------------------------------------------------------------------
def order_tag(sleeve: str, sym: str) -> str:
    """Unique client_order_id that starts with the sub-account name."""
    return f"{sleeve}-{datetime.now():%Y%m%d%H%M%S}-{sym}-{uuid.uuid4().hex[:6]}"


def sleeve_ledger(client: TradingClient, sleeve: str, universe: list) -> tuple[float, dict]:
    """Return (cash change, shares per symbol) from this sub-account's own
    filled orders since BOT_START_DATE. Buys cost cash, sells return it."""
    prefix = f"{sleeve}-"
    after = datetime.fromisoformat(config.BOT_START_DATE).replace(tzinfo=timezone.utc)
    cash, qty, seen = 0.0, {}, set()
    while True:
        batch = client.get_orders(GetOrdersRequest(
            status=QueryOrderStatus.CLOSED, after=after, limit=500,
            direction=Sort.ASC, symbols=universe))
        fresh = [o for o in batch if o.id not in seen]
        if not fresh:
            break
        for o in fresh:
            seen.add(o.id)
            if not (o.client_order_id or "").startswith(prefix):
                continue
            filled = float(o.filled_qty or 0)
            if filled > 0 and o.filled_avg_price:
                amount = filled * float(o.filled_avg_price)
                sign = 1 if o.side == OrderSide.BUY else -1
                cash -= sign * amount
                qty[o.symbol] = qty.get(o.symbol, 0.0) + sign * filled
        if len(batch) < 500:
            break
        after = batch[-1].submitted_at
    return cash, {s: q for s, q in qty.items() if q > 1e-9}


def _floor(x: float, places: int = 9) -> float:
    f = 10 ** places
    return math.floor(x * f) / f


# ---------------------------------------------------------------------------
# Orders
# ---------------------------------------------------------------------------
def submit(client: TradingClient, sleeve: str, sym: str, side: str, dollars: float,
           price: float, dry_run: bool, own_qty: float | None) -> None:
    """Send one order. own_qty = shares this sub-account holds (None = whole-account mode)."""
    if side != "sell_all":  # full exits are never capped
        dollars = min(dollars, config.MAX_ORDER_USD)
    tag = order_tag(sleeve, sym)

    if side == "sell_all" and own_qty is None:
        log.info("[%s] SELL ALL %s (~$%.2f)", sleeve, sym, dollars)
        if not dry_run:
            client.close_position(sym)
    else:
        order_side = OrderSide.BUY if side == "buy" else OrderSide.SELL
        asset = client.get_asset(sym)
        req, desc = None, ""
        if side == "buy" and asset.fractionable:
            req = MarketOrderRequest(symbol=sym, notional=round(dollars, 2), side=order_side,
                                     time_in_force=TimeInForce.DAY, client_order_id=tag)
            desc = f"${dollars:.2f}"
        else:
            if side == "sell_all":
                qty = own_qty
            else:
                qty = dollars / price
                if own_qty is not None:
                    qty = min(qty, own_qty)
            qty = _floor(qty) if asset.fractionable else math.floor(qty)
            if qty <= 0:
                log.info("[%s] Skip %s %s: less than one whole share", sleeve, side, sym)
                return
            req = MarketOrderRequest(symbol=sym, qty=qty, side=order_side,
                                     time_in_force=TimeInForce.DAY, client_order_id=tag)
            desc = f"{qty:g} shares (~${qty * price:.2f})"
        log.info("[%s] %s %s %s", sleeve, side.upper(), sym, desc)
        if not dry_run:
            client.submit_order(order_data=req)
    record_trade({
        "time": datetime.now().isoformat(timespec="seconds"),
        "strategy": sleeve, "symbol": sym, "side": side,
        "dollars": round(dollars, 2), "price": round(price, 2),
        "dry_run": dry_run, "paper": config.PAPER,
    })


def wait_for_fills(client: TradingClient, seconds: int = 60) -> None:
    """Pause until no orders are open, so buys don't clash with pending sells."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        if not client.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN)):
            return
        time.sleep(2)
    log.warning("Some orders still open after %ds; continuing with buys.", seconds)


# ---------------------------------------------------------------------------
# One strategy (sub-account or whole account)
# ---------------------------------------------------------------------------
def plan_sleeve(client: TradingClient, sleeve: str, capital: float | None,
                account_equity: float, account_day_change: float,
                all_positions: list, dry_run: bool) -> tuple[list, dict]:
    """Plan one strategy. Returns (orders, info for the brief).

    orders = [(sleeve, sym, side, dollars, price, own_qty)]
    """
    strategy_fn, universe = STRATEGIES[sleeve]
    closes = recent_closes(universe, feed=config.LIVE_FEED)
    prices = {s: float(closes[s].iloc[-1]) for s in universe}
    acct = {p.symbol: p for p in all_positions}
    flags: list[str] = []

    if capital is None:  # whole-account mode (original behaviour)
        own_qty = {}
        positions = {s: float(p.market_value) for s, p in acct.items()}
        equity, cash, day_change = account_equity, None, account_day_change
    else:
        cash_change, own_qty = sleeve_ledger(client, sleeve, universe)
        live_px = {s: float(acct[s].current_price) if s in acct else prices[s] for s in own_qty}
        positions = {s: q * live_px[s] for s, q in own_qty.items()}
        cash = capital + cash_change
        equity = cash + sum(positions.values())
        # Today's P&L: this sub-account's share of each position's intraday P&L.
        today_pl = 0.0
        for s, q in own_qty.items():
            if s in acct and float(acct[s].qty):
                today_pl += float(acct[s].unrealized_intraday_pl or 0) * q / float(acct[s].qty)
        start_of_day = equity - today_pl
        day_change = today_pl / start_of_day if start_of_day > 0 else 0.0
        log.info("[%s] Sub-account $%.2f (cash $%.2f, today %+.2f%%, started $%.0f on %s)",
                 sleeve, equity, cash, day_change * 100, capital, config.BOT_START_DATE)

    # --- Risk: drawdown throttle and drawdown kill -------------------------
    max_dd = config.max_drawdown_for(sleeve)
    history, start = risk.peak_inputs(sleeve, capital, equity)
    dd, peak = risk.drawdown(equity, history, start)
    m = risk.throttle(dd, max_dd)
    if dd >= max_dd and not risk.killed(sleeve):
        msg = f"drawdown {dd:.1%} hit the {max_dd:.0%} limit: selling to cash"
        flags.append("KILL: " + msg)
        if not dry_run:
            risk.kill(msg, sleeve)
    killed_reason = risk.killed(sleeve) or (flags[-1] if dd >= max_dd else None)
    log.info("[%s] Peak $%.2f, drawdown %.1f%% of %.0f%% limit, throttle %.2f",
             sleeve, peak, dd * 100, max_dd * 100, m)

    # --- Strategy decision, then risk adjustments --------------------------
    requested = strategy_fn(closes)
    targets = risk.cap_gross(risk.apply_throttle(requested, m, universe))
    if m < 1:
        flags.append(f"throttle {m:.2f}: risky positions scaled down (drawdown {dd:.1%})")
    if killed_reason:
        targets = {}
        flags.append(f"KILL SWITCH ON: {killed_reason}")
    log.info("[%s] Strategy wants: %s", sleeve, {k: round(v, 3) for k, v in requested.items()})
    if targets != requested:
        log.info("[%s] Risk-approved: %s", sleeve, {k: round(v, 3) for k, v in targets.items()} or "all cash")
    held = {s: round(v, 2) for s, v in positions.items() if s in universe}
    log.info("[%s] Current holdings: %s", sleeve, held or "none")
    budget = equity * config.ALLOCATION_PCT
    log.info("[%s] Budget: $%.2f", sleeve, budget)

    orders = plan_orders(targets, positions, prices, budget, universe)
    if day_change < -config.MAX_DAILY_LOSS_PCT:
        flags.append(f"HALT: down {-day_change:.1%} today (limit {config.MAX_DAILY_LOSS_PCT:.0%}), sells only")
        orders = risk.reduce_only(orders)
    age = risk.data_age_hours(closes)
    if age > config.MAX_DATA_AGE_HOURS:
        flags.append(f"STALE DATA: newest bar {age:.0f}h old (limit {config.MAX_DATA_AGE_HOURS:.0f}h), no buys")
        orders = risk.reduce_only(orders)
    for f in flags:
        log.warning("[%s] %s", sleeve, f)
    if not orders:
        log.info("[%s] Already on target. No trades needed.", sleeve)

    if not dry_run:
        risk.record_equity(sleeve, datetime.now().date().isoformat(), equity)

    invested = max(budget, 1e-9)  # same basis as the targets
    info = {
        "sleeve": sleeve, "capital": capital, "equity": equity, "cash": cash,
        "day_change": day_change, "peak": peak, "drawdown": dd, "max_dd": max_dd,
        "throttle": m, "killed": killed_reason, "flags": flags, "budget": budget,
        "requested": requested, "approved": targets,
        "current": {s: v / invested for s, v in positions.items() if s in universe},
        "orders": [(sym, side, usd) for sym, side, usd in orders],
        "closes": closes,
    }
    rows = [(sleeve, sym, side, usd, prices[sym],
             own_qty.get(sym, 0.0) if capital is not None else None)
            for sym, side, usd in orders]
    return rows, info


def control_commands(args) -> int | None:
    """--kill / --resume / --status. Return an exit code, or None to trade."""
    if args.kill is not None:
        target = args.sleeve or risk.ALL
        risk.kill(args.kill or "manual", target)
        report.log_event("kill", f"kill switch ON for {target}: {args.kill or 'manual'}", target)
        print(f"Kill switch ON for {target}. The next run sells it to cash. Undo: python bot.py --resume"
              + (f" --sleeve {target}" if args.sleeve else ""))
        return 0
    if args.resume:
        cleared = risk.resume(args.sleeve)
        for k in cleared:
            report.log_event("resume", f"kill switch OFF for {k}", k)
        print(f"Kill switch OFF for: {', '.join(cleared) or 'nothing was on'}")
        return 0
    if args.status:
        print(report.status_text())
        return 0
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="show the plan, place no orders")
    parser.add_argument("--force", action="store_true", help="ignore the trading-time window")
    parser.add_argument("--kill", nargs="?", const="", metavar="REASON",
                        help="turn the kill switch on (all, or one with --sleeve)")
    parser.add_argument("--resume", action="store_true", help="turn the kill switch off")
    parser.add_argument("--sleeve", help="sub-account name for --kill / --resume")
    parser.add_argument("--status", action="store_true", help="show kill switch, values and latest brief")
    args = parser.parse_args()

    code = control_commands(args)
    if code is not None:
        return code

    if not config.API_KEY or not config.SECRET_KEY:
        log.error("Missing ALPACA_API_KEY / ALPACA_SECRET_KEY in .env")
        return 1
    if not config.TRADING_ENABLED and not args.dry_run:
        log.warning("Kill switch is ON (TRADING_ENABLED=false). No trades.")
        return 0

    sleeves = config.SLEEVES or [(config.STRATEGY, None)]
    unknown = [n for n, _ in sleeves if n not in STRATEGIES]
    if unknown:
        log.error("Unknown strategy %s. Options: %s", unknown, list(STRATEGIES))
        return 1

    client = TradingClient(config.API_KEY, config.SECRET_KEY, paper=config.PAPER)
    log.info("=== Run start | %s | paper=%s | dry_run=%s ===",
             ", ".join(n if c is None else f"{n} (${c:.0f})" for n, c in sleeves),
             config.PAPER, args.dry_run)

    # 1. Market clock: trade only in the last minutes before the close.
    clock = with_retry(client.get_clock, "Market clock")
    minutes_to_close = (clock.next_close - clock.timestamp).total_seconds() / 60
    if not args.force:
        if not clock.is_open:
            log.info("Market closed. Nothing to do.")
            return 0
        if minutes_to_close > config.TRADE_WINDOW_MINUTES:
            log.info("%.0f min to close; waiting for the last %d min.",
                     minutes_to_close, config.TRADE_WINDOW_MINUTES)
            return 0

    # 2. Account and (whole-account mode) daily loss guard.
    account = with_retry(client.get_account, "Account")
    equity, last_equity = float(account.equity), float(account.last_equity)
    day_change = (equity / last_equity - 1) if last_equity else 0.0
    log.info("Account equity $%.2f (today %+.2f%%), buying power $%.2f",
             equity, day_change * 100, float(account.buying_power))
    if not config.SLEEVES and day_change < -config.MAX_DAILY_LOSS_PCT:
        log.warning("Account down %.1f%% today, over the %.1f%% limit. No trades.",
                    -day_change * 100, config.MAX_DAILY_LOSS_PCT * 100)
        return 0

    # 3. Plan every strategy (risk limits applied per sub-account).
    all_positions = with_retry(client.get_all_positions, "Positions")
    orders, infos, errors = [], [], []
    for name, capital in sleeves:
        try:
            rows, info = with_retry(
                lambda: plan_sleeve(client, name, capital, equity, day_change,
                                    all_positions, args.dry_run),
                f"[{name}] Planning")
            orders += rows
            infos.append(info)
        except Exception as exc:  # one broken strategy shouldn't stop the others
            log.error("[%s] Planning failed: %s", name, exc)
            errors.append(f"{name} planning failed: {exc}")

    # 4. Execute: all sells first, wait for them to fill, then all buys.
    sells = [o for o in orders if o[2].startswith("sell")]
    buys = [o for o in orders if o[2] == "buy"]
    sent = []
    for group in (sells, buys):
        for sleeve, sym, side, usd, price, own_qty in group:
            try:
                submit(client, sleeve, sym, side, usd, price, args.dry_run, own_qty)
                sent.append((sleeve, sym, side, min(usd, config.MAX_ORDER_USD) if side != "sell_all" else usd))
            except Exception as exc:  # keep going with the other orders
                log.error("[%s] Order failed for %s %s: %s", sleeve, side, sym, exc)
                errors.append(f"{sleeve} order failed for {side} {sym}: {exc}")
        if group is sells and sells and buys and not args.dry_run:
            wait_for_fills(client)

    # 5. Events, market read and the brief.
    try:
        path = report.after_run(infos, sent, errors, equity, args.dry_run)
        log.info("Brief written: %s", path)
    except Exception as exc:
        log.error("Brief failed: %s", exc)

    # 6. Weekly validator (after trading, so it never delays orders).
    if not args.dry_run and config.VALIDATE_EVERY_DAYS > 0:
        try:
            import validate
            if validate.report_age_days() >= config.VALIDATE_EVERY_DAYS:
                log.info("Validator report is old; re-running validate.py")
                validate.run(trials=config.VALIDATE_TRIALS or None, log=log.info)
        except Exception as exc:
            log.error("Validator failed: %s", exc)
    log.info("=== Run complete ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
