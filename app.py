"""XAUUSD Sweep Scanner - read-only dashboard.

Everything runs in the GitHub Actions monitor; this page only shows what it
saved in the repository (state.json, journal.json, config.json).
Streamlit secret needed:  GITHUB_REPO = "your-username/xau-sweep-scanner"
"""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import requests
import streamlit as st

import xs_config as config
from xs_engine import iso

st.set_page_config(page_title="XAUUSD Sweep Scanner",
                   page_icon=":chart_with_upwards_trend:", layout="centered")

REPO = config.get("GITHUB_REPO")
BRANCH = config.get("GITHUB_BRANCH", "main")


def fetch(name: str):
    """Read a JSON file from the public repository. None if missing."""
    url = f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/{name}"
    try:
        response = requests.get(url, timeout=15, headers={"Cache-Control": "no-cache"})
        return response.json() if response.status_code == 200 else None
    except Exception:
        return None


def money(v):
    return "--" if v is None else f"{float(v):.2f}"


st.title("XAUUSD SWEEP SCANNER")
st.caption("Liquidity sweep + market structure shift + fair value gap retest, "
           "aligned with the 1H bias. Alerts go to your phone.")

if not REPO:
    st.error('Add this in the app Secrets:  GITHUB_REPO = "your-username/xau-sweep-scanner"')
    st.stop()

state = fetch("state.json")
cfg = fetch("config.json") or {}
journal = fetch("journal.json") or []

tab_dash, tab_journal, tab_settings = st.tabs(["Dashboard", "Journal", "Settings"])


@st.fragment(run_every=60)
def dashboard() -> None:
    state = fetch("state.json")
    if st.button("Refresh now"):
        st.rerun()
    if not state or not state.get("heartbeat_ms"):
        st.info("Waiting for the monitor's first update. Run the workflow in the "
                "Actions tab of your repository.")
        return

    age_min = (datetime.now(timezone.utc).timestamp() * 1000 - state["heartbeat_ms"]) / 60000
    paused = bool(state.get("paused"))
    if state.get("disabled"):
        st.info("SCANNER DISABLED in config.json")
    elif age_min > (300 if paused else 75):
        st.error(f"MONITOR OFFLINE - last update {int(age_min)} min ago. "
                 "Check the Actions tab of your repository.")
    elif paused:
        st.info("PAUSED - market closed (weekend).")
    else:
        st.success(f"SCANNING - last saved update {int(age_min)} min ago")
    if state.get("last_error"):
        st.warning(f"Last monitor error: {state['last_error']}")

    snap = state.get("snapshot")
    if not snap:
        st.write("No scan saved yet.")
        return

    st.caption(f"Data as of {snap.get('last_candle')} UTC. The page is saved every "
               "30 minutes or when a setup changes; your phone alerts are live.")
    bias = snap["bias"]
    c1, c2, c3 = st.columns(3)
    c1.metric("XAUUSD", money(snap.get("price")))
    c2.metric("1H bias", bias["bias"])
    c3.metric("Session", snap["session"] + (" *" if snap.get("killzone") else ""))
    st.caption("* = inside a killzone (setups are only taken there). "
               f"5M ATR {money(snap.get('atr'))} | range mid {money(bias.get('mid'))}")

    st.subheader("ACTIVE SETUP")
    active = [s for s in snap["setups"] if s["status"] in ("PENDING", "OPEN")]
    with st.container(border=True):
        if active:
            s = active[-1]
            label = "TRADE ACTIVE" if s["status"] == "OPEN" else "LIMIT ORDER WAITING"
            st.markdown(f"### {s['direction']} - {label}")
            x1, x2, x3 = st.columns(3)
            x1.metric("Entry", money(s["entry"]))
            x2.metric("Stop Loss", money(s["sl"]))
            x3.metric("Take Profit", money(s["tp"]))
            st.caption(f"RR {s['rr']:.2f}:1 | target {s['tp_label']} | swept {s['level']} "
                       f"at {money(s['level_price'])} | bias {s['bias']}")
        else:
            st.markdown("**NO ACTIVE SETUP**")
            st.caption("Waiting for a liquidity sweep inside the London / New York "
                       "killzone that agrees with the 1H bias.")

    st.subheader("LIQUIDITY LEVELS")
    if snap["levels"]:
        st.dataframe(pd.DataFrame(snap["levels"]).rename(columns={"name": "Level", "price": "Price"}),
                     hide_index=True, use_container_width=True)
    else:
        st.write("Levels appear once the Asian session is complete.")

    st.subheader("RECENT SETUPS")
    rows = [{"Ready (UTC)": iso(s["ready_ms"]), "Dir": s["direction"], "Level": s["level"],
             "Entry": round(s["entry"], 2), "SL": round(s["sl"], 2), "TP": round(s["tp"], 2),
             "RR": round(s["rr"], 2), "Status": s["status"],
             "R": None if s["r"] is None else round(s["r"], 2)}
            for s in reversed(snap["setups"])]
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    else:
        st.write("No setups in the last 3 days of data.")


with tab_dash:
    dashboard()

with tab_journal:
    st.subheader("Trading journal")
    closed = [t for t in journal if t.get("status") in ("TP", "SL", "BE")]
    wins = sum(1 for t in closed if t["status"] == "TP")
    gains = sum(t.get("result_r", 0) for t in closed if t.get("result_r", 0) > 0)
    losses_r = -sum(t.get("result_r", 0) for t in closed if t.get("result_r", 0) < 0)
    total_r = sum(t.get("result_r", 0) for t in closed)
    a, b, c = st.columns(3)
    a.metric("Trades", len(journal))
    b.metric("Wins", wins)
    c.metric("Win rate", f"{wins / len(closed) * 100:.1f}%" if closed else "--")
    d, e = st.columns(2)
    d.metric("Total R", f"{total_r:+.2f}R")
    e.metric("Profit factor", f"{gains / losses_r:.2f}" if losses_r > 0 else ("inf" if gains > 0 else "--"))
    if journal:
        frame = pd.DataFrame(journal)
        wanted = ["opened_at", "direction", "entry", "sl", "tp", "rr", "status", "exit",
                  "result_r", "level", "session", "bias"]
        st.dataframe(frame[[col for col in wanted if col in frame.columns]],
                     hide_index=True, use_container_width=True)
    else:
        st.write("No trades yet.")

with tab_settings:
    st.subheader("Settings (read-only)")
    st.caption("To change a setting: open config.json in your GitHub repository, tap the "
               "pencil icon, edit the value, and commit. The monitor picks it up within 5 minutes. "
               'Set "enabled": false to pause the scanner.')
    shown = {k: v for k, v in cfg.items() if k != "blackouts"}
    st.json(shown if shown else {"info": "config.json not found"})
