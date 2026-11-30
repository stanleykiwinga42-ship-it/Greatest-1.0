"""
XAUUSD Sweep Scanner - background monitor (runs in GitHub Actions).

Reads config.json, scans XAUUSD every POLL_SECONDS, sends ntfy alerts, and
commits state.json + journal.json back to the repository so nothing is lost
between runs.   Test alerts:  python monitor.py --test
"""

from __future__ import annotations

import os
import sys
import time
from datetime import datetime, timezone

import xs_market as market
import xs_notify as notify
import xs_store as store
from xs_engine import DEFAULT_SETTINGS, parse_blackouts
from xs_runner import Services, run_tick

POLL_SECONDS = float(os.environ.get("POLL_SECONDS", "60"))
MONITOR_MINUTES = float(os.environ.get("MONITOR_MINUTES", "345"))
PAUSE_WEEKEND = os.environ.get("WEEKEND_PAUSE", "on").lower() != "off"
SYNC_SECONDS = 300
H1_REFRESH_SECONDS = 600
HEARTBEAT_MINUTES = 30
HEARTBEAT_PAUSED_MINUTES = 120

DEFAULT_CONFIG = {"enabled": True, "run_id": "1", **DEFAULT_SETTINGS}


def market_paused(now: datetime | None = None) -> bool:
    """Gold is closed from Friday ~22:00 UTC to Sunday ~22:00 UTC."""
    if not PAUSE_WEEKEND:
        return False
    now = now or datetime.now(timezone.utc)
    day, hour = now.weekday(), now.hour
    return day == 5 or (day == 4 and hour >= 22) or (day == 6 and hour < 22)


def load_config() -> dict:
    config = {**DEFAULT_CONFIG, **(store.read_json("config.json", {}) or {})}
    config["blackouts"] = parse_blackouts(config.get("blackout_text", ""))
    return config


def alert(title, message, direction=None, result=None):
    outcome = notify.send(title, message, direction=direction, result=result)
    if not outcome["ok"]:
        print("ALERT FAILED:", outcome["message"], flush=True)
    return outcome


SERVICES = Services(notify=alert, journal_add=store.journal_add,
                    journal_update=store.journal_update)


def signature(state: dict) -> str:
    """Changes only when something worth saving happened."""
    alerted = {k: sorted(v) for k, v in (state.get("alerted") or {}).items()}
    setups = [(s["id"], s["status"]) for s in (state.get("snapshot") or {}).get("setups", [])]
    return repr((state.get("start_id"), alerted, setups))


def new_context() -> dict:
    return {"state": store.read_json("state.json", {}) or {}, "h1": [], "h1_at": 0.0,
            "last_sync": time.time(), "last_commit": 0.0, "sig": None}


def hourly(ctx: dict) -> list:
    if time.time() - ctx["h1_at"] > H1_REFRESH_SECONDS or not ctx["h1"]:
        ctx["h1"] = market.fetch_candles("1h", 300)
        ctx["h1_at"] = time.time()
    return ctx["h1"]


def save(ctx: dict, message: str, force: bool = False) -> None:
    state = ctx["state"]
    sig = signature(state)
    due = (time.time() - ctx["last_commit"]) / 60 >= (
        HEARTBEAT_PAUSED_MINUTES if state.get("paused") else HEARTBEAT_MINUTES)
    if not (force or due or sig != ctx["sig"]):
        return
    store.write_json("state.json", state)
    if store.commit_push(message):
        ctx["last_commit"] = time.time()
    ctx["sig"] = sig


def step(ctx: dict) -> float:
    """One pass. Returns the seconds to wait before the next one."""
    if time.time() - ctx["last_sync"] > SYNC_SECONDS:
        store.pull()
        ctx["last_sync"] = time.time()

    config = load_config()
    state = ctx["state"]
    now = datetime.now(timezone.utc)
    now_ms = now.timestamp() * 1000
    state["heartbeat_ms"] = now_ms

    if not config["enabled"]:
        if state.get("start_id") is not None:          # next enable = fresh start
            state.update({"start_id": None, "alerted": {}, "snapshot": None})
        state.update({"paused": False, "disabled": True, "last_error": None})
        save(ctx, "scanner disabled")
        return 60
    state["disabled"] = False

    if market_paused(now):
        state["paused"] = True
        save(ctx, "market closed")
        return 300
    state["paused"] = False

    try:
        m5 = market.fetch_candles("5min", 900)
        h1 = hourly(ctx)
    except Exception as error:
        state["last_error"] = str(error)
        print("data error:", error, flush=True)
        save(ctx, "data error")
        return max(POLL_SECONDS, 30)

    app = {"start_id": str(config["run_id"]), "settings": config}
    ctx["state"], lines = run_tick(app, state, m5, h1, SERVICES, now_ms)
    ctx["state"].update({"heartbeat_ms": now_ms, "paused": False, "last_error": None})
    for line in lines:
        print(now.isoformat(), line, flush=True)
    save(ctx, "scanner update", force=bool(lines))
    return POLL_SECONDS


def main() -> None:
    if "--test" in sys.argv:
        outcome = notify.send("Test notification", "XAUUSD Sweep Scanner test alert",
                              direction="BUY")
        print(outcome["message"])
        sys.exit(0 if outcome["ok"] else 1)

    store.pull()
    ctx = new_context()
    deadline = time.time() + MONITOR_MINUTES * 60
    print(f"monitor started for {MONITOR_MINUTES:g} min (poll {POLL_SECONDS:g}s)", flush=True)
    while time.time() < deadline:
        try:
            wait = step(ctx)
        except Exception as error:
            print("tick failed:", error, flush=True)
            wait = max(POLL_SECONDS, 30)
        time.sleep(wait)
    save(ctx, "monitor window finished", force=True)
    print("monitor window finished - the next scheduled run continues", flush=True)


if __name__ == "__main__":
    main()
