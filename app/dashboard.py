"""Stock screener dashboard (Streamlit).

Run locally:  DATABASE_URL=... streamlit run app/dashboard.py
Secrets (Streamlit Cloud): DATABASE_URL, APP_PASSWORD, KITE_API_KEY, KITE_API_SECRET
"""
from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _drop_stale_screener_modules() -> None:
    """Streamlit only reloads this file when new code is pushed, not the screener package it
    imports. When any screener/*.py file has changed since it was imported, forget the old
    modules so the imports below load the new code, with no manual app reboot."""
    stamp = max(p.stat().st_mtime for p in (ROOT / "screener").rglob("*.py"))
    loaded = sys.modules.get("screener")
    if loaded is not None and getattr(loaded, "_code_stamp", None) != stamp:
        for name in [m for m in sys.modules if m == "screener" or m.startswith("screener.")]:
            del sys.modules[name]
    import screener
    screener._code_stamp = stamp


_drop_stale_screener_modules()
from screener import db  # noqa: E402
from screener.engine import cleanup, rules  # noqa: E402
from screener.engine.screens import all_screens  # noqa: E402
from screener.engine.technicals import ema  # noqa: E402

st.set_page_config(page_title="Small-cap screener", layout="wide")


def secret(name: str, default: str = "") -> str:
    try:
        return st.secrets[name]
    except Exception:
        return os.getenv(name, default)


# ------------------------------------------------------------------ auth
def check_password() -> bool:
    pw = secret("APP_PASSWORD")
    if not pw or st.session_state.get("authed"):
        return True
    entered = st.text_input("Password", type="password")
    if entered and entered == pw:
        st.session_state["authed"] = True
        st.rerun()
    elif entered:
        st.error("Wrong password")
    return False


if not check_password():
    st.stop()


@st.cache_resource
def engine():
    return db.get_engine(secret("DATABASE_URL", "sqlite:///data/screener.db"))


def data_version() -> str:
    """Changes whenever a data job finishes, so the cached frame reloads right after a refresh."""
    from sqlalchemy import func
    with engine().connect() as conn:
        return str(conn.execute(select(func.max(db.job_runs.c.finished_at))).scalar())


@st.cache_data(ttl=3600, show_spinner="Loading data…")
def frame(version: str) -> pd.DataFrame:
    return rules.load_frame(engine())


def start_market_refresh() -> str | None:
    """Start the GitHub 'Market data refresh' workflow (prices, technicals, cleanup, alerts).
    Returns an error message, or None when it started."""
    import requests
    token = secret("GH_TOKEN")
    if not token:
        return "Add a GH_TOKEN secret to the dashboard so it can start the refresh."
    repo = secret("GH_REPO", "NRCSubs/Test_RnD_NRC")
    r = requests.post(f"https://api.github.com/repos/{repo}/actions/workflows/market.yml/dispatches",
                      headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                      json={"ref": "main"}, timeout=20)
    return None if r.status_code == 204 else f"GitHub refused the refresh ({r.status_code}): {r.text[:200]}"


def freshness() -> dict:
    """Latest price date and the state of the most recent price and technicals runs."""
    from sqlalchemy import func
    j = db.job_runs.c
    out = {}
    with engine().connect() as conn:
        out["prices_to"] = conn.execute(select(func.max(db.prices_daily.c.date))
                                        .where(db.prices_daily.c.symbol != db.BENCHMARK_SYMBOL)).scalar()
        for job in ("prices", "metrics"):
            out[job] = conn.execute(select(j.status, j.started_at, j.finished_at, j.detail).where(j.job == job)
                                    .order_by(j.started_at.desc()).limit(1)).first()
    return out


@st.fragment(run_every="30s")
def watch_refresh(version_at_start: str) -> None:
    """While a refresh runs, check every 30 seconds and reload the page once new data lands."""
    if data_version() != version_at_start:
        st.rerun(scope="app")


def ist(ts) -> str:
    if ts is None:
        return "never"
    return pd.Timestamp(ts).tz_convert("Asia/Kolkata").strftime("%d %b, %I:%M %p")


SCREENS = all_screens()

# ------------------------------------------------------------------ Kite login callback
params = st.query_params
if "request_token" in params and params.get("status") == "success":
    from screener.sources.kite import exchange_access_token
    try:
        token = exchange_access_token(secret("KITE_API_KEY"), secret("KITE_API_SECRET"), params["request_token"])
        db.upsert(engine(), db.settings, [{"key": "kite_access_token", "value": token, "updated_at": db.now()}])
        err = start_market_refresh()
        if err:
            st.warning(f"Kite connected, but the price refresh did not start: {err}")
        else:
            st.success("Kite connected. Prices and technicals are refreshing now and will appear here in "
                       "about 10 minutes. This page updates by itself once they land.")
    except Exception as e:
        st.error(f"Kite login failed: {e}")
    st.query_params.clear()


# ------------------------------------------------------------------ presets
def load_presets() -> dict:
    with engine().connect() as conn:
        rows = conn.execute(select(db.settings.c.key, db.settings.c.value).where(db.settings.c.key.like("preset:%"))).all()
    return {k.removeprefix("preset:"): json.loads(v) for k, v in rows}


def save_preset(name: str, cfg: dict) -> None:
    db.upsert(engine(), db.settings, [{"key": f"preset:{name}", "value": json.dumps(cfg), "updated_at": db.now()}])


OPS = [">", ">=", "<", "<=", "==", "between", "is_true"]
DEFAULT_COLS = ["name", "sector", "mcap_cr", "current_price", "return_on_capital_employed", "debt_to_equity",
                "sales_growth_3years", "price_to_earning", "rs_change_6m", "week_volume_ratio", "ai_overall"]


def build_condition(cfg: dict) -> dict:
    parts = [{"screen": s} for s in cfg["screens"]]
    for r in cfg["custom"]:
        if r.get("field"):
            c = {"field": r["field"], "op": r["op"]}
            if r["op"] == "between":
                c["value"] = [r["value"], r.get("value2", r["value"])]
            elif r["op"] != "is_true":
                c["value"] = r["value"]
            parts.append(c)
    if not parts:
        return {"all": []}
    return {"all": parts} if cfg["mode"] == "AND" else {"any": parts}


# ------------------------------------------------------------------ sidebar: screen builder
data = frame(data_version())
fields = sorted(c for c in data.columns if pd.api.types.is_numeric_dtype(data[c]))
presets = load_presets()

with st.sidebar:
    st.header("Screen builder")
    chosen = st.selectbox("Load a saved screen", ["(new)"] + sorted(presets))
    cfg = presets.get(chosen, {"screens": [], "mode": "AND", "custom": [], "disabled_rules": [], "sort": "mcap_cr",
                               "columns": DEFAULT_COLS})
    groups = {}
    for name, s in SCREENS.items():
        groups.setdefault(s.get("group", "other"), []).append(name)
    picked = []
    for g in ["technical", "fundamental", "book", "combined"]:
        picked += st.multiselect(g.capitalize(), sorted(groups.get(g, [])),
                                 default=[s for s in cfg["screens"] if s in groups.get(g, [])],
                                 format_func=lambda n: f"{n} — {SCREENS[n]['description'][:60]}")
    mode = st.radio("Combine with", ["AND", "OR"], index=0 if cfg["mode"] == "AND" else 1, horizontal=True)

    st.subheader("Custom conditions")
    n_custom = st.number_input("How many", 0, 10, len(cfg["custom"]))
    custom = []
    for i in range(int(n_custom)):
        prev = cfg["custom"][i] if i < len(cfg["custom"]) else {}
        c1, c2, c3 = st.columns([3, 1.3, 1.5])
        f = c1.selectbox("Field", fields, index=fields.index(prev["field"]) if prev.get("field") in fields else 0, key=f"f{i}")
        o = c2.selectbox("Op", OPS, index=OPS.index(prev.get("op", ">")), key=f"o{i}")
        v = c3.number_input("Value", value=float(prev.get("value", 0)), key=f"v{i}")
        row = {"field": f, "op": o, "value": v}
        if o == "between":
            row["value2"] = st.number_input("and", value=float(prev.get("value2", v)), key=f"v2{i}")
        custom.append(row)

    st.subheader("Cleanup filter")
    use_cleanup = st.toggle("Apply cleanup", True)
    disabled = set()
    with st.expander("Rules"):
        for r in cleanup.REJECT_RULES:
            if not st.checkbox(r["label"], r["id"] not in cfg.get("disabled_rules", []), key=f"rule_{r['id']}"):
                disabled.add(r["id"])

    sort_by = st.selectbox("Sort by", fields, index=fields.index(cfg.get("sort", "mcap_cr")) if cfg.get("sort") in fields else 0)
    ascending = st.toggle("Ascending", False)
    columns = st.multiselect("Columns", sorted(data.columns), default=[c for c in cfg.get("columns", DEFAULT_COLS) if c in data.columns])

    new_cfg = {"screens": picked, "mode": mode, "custom": custom, "disabled_rules": sorted(disabled),
               "sort": sort_by, "columns": columns}
    name = st.text_input("Save as", "" if chosen == "(new)" else chosen)
    if st.button("Save screen") and name:
        save_preset(name, new_cfg)
        st.success(f"Saved {name}")

    st.divider()
    api_key = secret("KITE_API_KEY")
    if api_key:
        st.link_button("Connect Kite (daily)", f"https://kite.zerodha.com/connect/login?v=3&api_key={api_key}")
    fresh = freshness()
    st.caption(f"Prices up to **{fresh['prices_to'] or 'none'}**")
    running = [job for job in ("prices", "metrics") if fresh[job] is not None and fresh[job].status == "running"]
    if running:
        st.info(f"Refreshing {' and '.join(running)} (started {ist(fresh[running[0]].started_at)}). "
                "This page reloads when it finishes.")
        watch_refresh(data_version())
    else:
        last = fresh["metrics"]
        if last is not None:
            st.caption(f"Technicals last updated {ist(last.finished_at)}")
        if fresh["prices"] is not None and fresh["prices"].status == "error":
            st.error("The last price refresh failed: " + fresh["prices"].detail.strip().splitlines()[-1][:200])
    if st.button("Refresh prices now"):
        err = start_market_refresh()
        if err:
            st.error(err)
        else:
            st.success("Started. New prices and technicals in about 10 minutes.")

# ------------------------------------------------------------------ results
tab_results, tab_stock, tab_bt, tab_rejects = st.tabs(["Results", "Stock card", "Backtests", "Cleanup report"])
base = cleanup.clean(data, disabled=disabled) if use_cleanup else data
cond = build_condition(new_cfg)
try:
    result = rules.run(base, cond, SCREENS, sort_by=sort_by, ascending=ascending)
except Exception as e:
    st.error(f"Could not run the screen: {e}")
    result = base.iloc[0:0]

with tab_results:
    c1, c2, c3 = st.columns(3)
    c1.metric("Universe", f"{len(data):,}")
    c2.metric("After cleanup", f"{len(base):,}")
    c3.metric("Matches", f"{len(result):,}")
    shown = result[[c for c in columns if c in result.columns]]
    st.dataframe(shown, use_container_width=True, height=600)
    st.download_button("Download CSV", shown.to_csv().encode(), "screen.csv", "text/csv")
    if picked:
        st.caption("Which screens each match passes")
        st.dataframe(rules.screen_breakdown(result, picked, SCREENS), use_container_width=True)

# ------------------------------------------------------------------ stock card
with tab_stock:
    options = list(result.index) or list(base.index)
    sym = st.selectbox("Stock", options, format_func=lambda s: f"{s} — {data.at[s, 'name']}" if s in data.index else s)
    if sym:
        row = data.loc[sym]
        st.subheader(f"{row.get('name')} ({sym})")
        st.caption(f"{row.get('sector') or ''} · {row.get('industry') or ''} · ₹{row.get('mcap_cr', 0):,.0f} Cr")
        if row.get("excluded"):
            st.warning(f"Excluded by cleanup: {row.get('exclude_reason')}")
        passes = rules.screen_breakdown(data.loc[[sym]], list(SCREENS), SCREENS).iloc[0]
        st.write("**Passes:** " + (", ".join(passes[passes].index) or "none"))

        p = db.prices_daily.c
        with engine().connect() as conn:
            px = pd.DataFrame(conn.execute(select(p.date, p.close, p.volume).where(p.symbol == sym).order_by(p.date)).all(),
                              columns=["date", "close", "volume"])
            bench = pd.DataFrame(conn.execute(select(p.date, p.close).where(p.symbol == db.BENCHMARK_SYMBOL).order_by(p.date)).all(),
                                 columns=["date", "bench"])
            ai = conn.execute(select(db.ai_assessments.c.result, db.ai_assessments.c.as_of)
                              .where(db.ai_assessments.c.symbol == sym).order_by(db.ai_assessments.c.as_of.desc())).first()
        if not px.empty:
            px = px.merge(bench, on="date", how="left").tail(750)
            fig = go.Figure()
            fig.add_scatter(x=px["date"], y=px["close"], name="Close")
            fig.add_scatter(x=px["date"], y=ema(px["close"], 50), name="50 EMA")
            fig.add_scatter(x=px["date"], y=ema(px["close"], 200), name="200 EMA")
            rs = px["close"] / px["bench"].ffill()
            fig.add_scatter(x=px["date"], y=rs / rs.iloc[0] * px["close"].iloc[0], name="RS vs Nifty 500 (scaled)",
                            line={"dash": "dot"})
            fig.update_layout(height=420, margin={"t": 20, "b": 20})
            st.plotly_chart(fig, use_container_width=True)
        metrics = row.drop(labels=[c for c in ["name", "sector", "industry", "nse_symbol", "exclude_reason"] if c in row.index])
        st.dataframe(metrics.dropna().to_frame("value"), use_container_width=True, height=400)
        if ai:
            res = json.loads(ai[0])
            st.subheader(f"AI judgement ({pd.Timestamp(ai[1]).date()})")
            st.write(res.get("summary", ""))
            for k in ["pricing_power", "management_execution", "tailwinds", "market_share_gain", "governance"]:
                item = res.get(k) or {}
                with st.expander(f"{k.replace('_', ' ').title()}: {item.get('score')}/10 ({item.get('confidence')})"):
                    st.write(item.get("reasoning", ""))
                    for q in item.get("quotes", []):
                        st.markdown(f"> {q}")
            if res.get("red_flags"):
                st.error("Red flags: " + "; ".join(res["red_flags"]))

# ------------------------------------------------------------------ cleanup report
with tab_rejects:
    reasons = cleanup.reject_reasons(data)
    counts = pd.DataFrame({"rule": [r["label"] for r in cleanup.REJECT_RULES],
                           "rejected": [int(reasons[r["id"]].sum()) for r in cleanup.REJECT_RULES]})
    st.dataframe(counts, use_container_width=True, hide_index=True)

# ------------------------------------------------------------------ backtests
with tab_bt:
    st.caption("Backtests run on GitHub (Actions → Backtest screens) using only data that was public on each date. "
               "The universe excludes delisted stocks, so treat results as comparisons between screens.")
    b = db.backtest_runs.c
    with engine().connect() as conn:
        runs = pd.DataFrame(conn.execute(select(b.id, b.created_at, b.screen, b.params, b.summary, b.skipped_fields)
                                         .order_by(b.id.desc()).limit(50)).all(),
                            columns=["id", "created_at", "screen", "params", "summary", "skipped"])
    if runs.empty:
        st.info("No backtests yet.")
    else:
        table = pd.concat([runs[["id", "screen"]], runs["params"].map(json.loads).apply(pd.Series),
                           runs["summary"].map(json.loads).apply(pd.Series)], axis=1)
        st.dataframe(table, use_container_width=True, hide_index=True)
        pick = st.selectbox("Show run", runs["id"], format_func=lambda i: f"#{i} {runs.set_index('id').at[i, 'screen']}")
        with engine().connect() as conn:
            per = pd.read_json(io.StringIO(conn.execute(select(b.periods).where(b.id == int(pick))).scalar() or "[]"))
        if not per.empty:
            eq = pd.DataFrame({"date": per["date"], "Screen": (1 + per["portfolio_return"]).cumprod(),
                               "Nifty 500": (1 + per["nifty500_return"]).cumprod()})
            st.line_chart(eq.set_index("date"))
            st.dataframe(per, use_container_width=True, hide_index=True)
        skipped = json.loads(runs.set_index("id").at[pick, "skipped"] or "[]")
        if skipped:
            st.warning("Not tested (no history for these fields): " + ", ".join(skipped))
