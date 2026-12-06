"""Alerts page (Phase 7): rules, history, Discord delivery settings and the daily briefing."""

from datetime import datetime, time
from typing import Any

from common import DISCLAIMER, call
from guide import guide_button

import streamlit as st

STATUS = {
    "sent": "✅ sent",
    "pending": "⏳ waiting",
    "expired": "⌛ expired",
    "failed": "❌ failed",
}
ICONS = {
    "rating_change": "🔁",
    "score_cross": "📈",
    "pattern": "📊",
    "insider_buying": "🧑‍💼",
    "news_event": "📰",
    "pump_warning": "⚠️",
    "earnings_soon": "📅",
    "briefing": "☀️",
    "autopilot": "🤖",
}
STARTER_RULES = ["rating_change", "pattern", "insider_buying", "news_event", "pump_warning"]
TIMEZONES = [
    "America/Toronto",
    "America/Vancouver",
    "America/Edmonton",
    "America/Winnipeg",
    "America/Halifax",
    "America/St_Johns",
    "America/New_York",
    "America/Chicago",
    "America/Denver",
    "America/Los_Angeles",
    "Europe/London",
    "UTC",
]


def _when(iso: str | None) -> str:
    if not iso:
        return ""
    return datetime.fromisoformat(iso).astimezone().strftime("%a %b %d %H:%M")


def _hhmm(v: str | None, default: time) -> time:
    if not v:
        return default
    h, m = v.split(":")[:2]
    return time(int(h), int(m))


def _model_choice(models: list[dict[str, Any]], key: str, current: int | None = None) -> int | None:
    options: list[int | None] = [None] + [m["id"] for m in models]
    names = {m["id"]: m["name"] for m in models}
    return st.selectbox(
        "Model",
        options,
        index=options.index(current) if current in options else 0,
        format_func=lambda v: "Default model" if v is None else names.get(v, str(v)),
        key=key,
    )


def _params_form(
    kind: str,
    kinds: dict[str, Any],
    models: list[dict[str, Any]],
    initial: dict[str, Any] | None = None,
    prefix: str = "ar",
) -> dict[str, Any]:
    """Inputs for one rule kind, starting from `initial` (a saved rule) or the defaults;
    returns its params. `prefix` keeps widget keys apart (new rule vs editing rule N)."""
    defaults = next(k["defaults"] for k in kinds["kinds"] if k["kind"] == kind)
    defaults = {**defaults, **(initial or {})}
    p: dict[str, Any] = {}
    if kind == "rating_change":
        p["profile_id"] = _model_choice(models, f"{prefix}-model-rc", defaults.get("profile_id"))
        p["to_ratings"] = st.multiselect(
            "Only when the new rating is (empty = any change)",
            kinds["ratings"],
            default=defaults.get("to_ratings", []),
            key=f"{prefix}-to",
        )
    elif kind == "score_cross":
        p["profile_id"] = _model_choice(models, f"{prefix}-model-sc", defaults.get("profile_id"))
        c1, c2 = st.columns(2)
        p["direction"] = c1.radio(
            "Direction",
            ["above", "below"],
            horizontal=True,
            key=f"{prefix}-dir",
            index=0 if defaults.get("direction", "above") == "above" else 1,
            format_func=lambda d: "Rises above" if d == "above" else "Falls below",
        )
        p["threshold"] = c2.slider(
            "Score level (0-100)", 0, 100, int(defaults["threshold"]), key=f"{prefix}-thr"
        )
    elif kind == "pattern":
        labels = {e["key"]: e["label"] for e in kinds["patterns"]}
        p["events"] = st.multiselect(
            "Chart events",
            list(labels),
            default=defaults["events"],
            format_func=lambda k: labels[k],
            key=f"{prefix}-pat",
        )
    elif kind == "insider_buying":
        p["min_value_usd"] = st.number_input(
            "Smallest purchase to report (US$)",
            0,
            100_000_000,
            int(defaults["min_value_usd"]),
            step=25_000,
            key=f"{prefix}-ins",
        )
    elif kind == "news_event":
        labels = {e["key"]: e["label"] for e in kinds["news_events"]}
        p["events"] = st.multiselect(
            "News events",
            list(labels),
            default=defaults["events"],
            format_func=lambda k: labels[k],
            key=f"{prefix}-news",
        )
        p["min_relevance"] = st.slider(
            "How clearly the headline must be about the stock",
            0.0,
            1.0,
            float(defaults["min_relevance"]),
            0.05,
            key=f"{prefix}-rel",
            help="0.5 = the default. Higher = fewer headlines that only mention the stock.",
        )
    elif kind == "pump_warning":
        p["min_risk"] = st.slider(
            "Warning strength", 0.1, 1.0, float(defaults["min_risk"]), 0.05, key=f"{prefix}-pump"
        )
    elif kind == "earnings_soon":
        p["days_ahead"] = st.number_input(
            "Days before the report", 1, 30, int(defaults["days_ahead"]), key=f"{prefix}-earn"
        )
    return p


def _rules_tab(kinds: dict[str, Any], models: list[dict[str, Any]]) -> None:
    watchlists = call(lambda c: c.watchlists()) or []
    rules = call(lambda c: c.alert_rules()) or []
    labels = {k["kind"]: k["label"] for k in kinds["kinds"]}
    wl_names = {w["id"]: w["name"] for w in watchlists}

    if not rules:
        st.info("No alert rules yet. Start with the recommended set, or add your own below.")
        if st.button("Add recommended rules", type="primary"):
            for kind in STARTER_RULES:
                call(lambda c, k=kind: c.create_alert_rule({"kind": k, "params": {}}))
            st.rerun()
    for r in rules:
        c1, c2, c3 = st.columns([6, 1.2, 1])
        c1.markdown(
            f"{ICONS.get(r['kind'], '•')} **{r['label']}**: {r['summary']}  \n"
            f"<small>{r['watchlist']}</small>",
            unsafe_allow_html=True,
        )
        on = c2.toggle("On", value=r["enabled"], key=f"ar-on-{r['id']}")
        if on != r["enabled"]:
            body = {k: r[k] for k in ("kind", "params", "watchlist_id")} | {"enabled": on}
            call(lambda c, rid=r["id"], b=body: c.update_alert_rule(rid, b))
            st.rerun()
        if c3.button("Delete", key=f"ar-del-{r['id']}", type="tertiary"):
            call(lambda c, rid=r["id"]: c.delete_alert_rule(rid))
            st.rerun()
        with st.expander("Edit", expanded=False):
            pre = f"edit{r['id']}"
            params = _params_form(r["kind"], kinds, models, r["params"], prefix=pre)
            wl_opts: list[int | None] = [None, *wl_names]
            cur = r["watchlist_id"] if r["watchlist_id"] in wl_opts else None
            wl_id = st.selectbox(
                "For stocks on",
                wl_opts,
                index=wl_opts.index(cur),
                format_func=lambda v: "All my watchlists" if v is None else wl_names[v],
                key=f"{pre}-wl",
            )
            if st.button("Save changes", key=f"{pre}-save"):
                body = {
                    "kind": r["kind"],
                    "params": params,
                    "watchlist_id": wl_id,
                    "enabled": r["enabled"],
                }
                if call(lambda c, rid=r["id"], b=body: c.update_alert_rule(rid, b)):
                    st.rerun()

    st.subheader("Add a rule")
    kind = st.selectbox(
        "Alert me when", list(labels), format_func=lambda k: labels[k], key="ar-kind"
    )
    st.caption(next(k["description"] for k in kinds["kinds"] if k["kind"] == kind))
    params = _params_form(kind, kinds, models)
    wl_options: list[int | None] = [None, *wl_names]
    wl = st.selectbox(
        "For stocks on",
        wl_options,
        format_func=lambda v: "All my watchlists" if v is None else wl_names[v],
        key="ar-wl",
    )
    if st.button("Add rule", type="primary"):
        body = {"kind": kind, "params": params, "watchlist_id": wl}
        if call(lambda c: c.create_alert_rule(body)):
            st.success("Rule added.")
            st.rerun()


def _history_tab() -> None:
    c1, c2, _ = st.columns([1.3, 1.3, 4])
    if c1.button("Check rules now", help="Look for new alerts and send what's waiting."):
        res = call(lambda c: c.run_alerts())
        if res:
            msg = f"{res['raised']} new alert(s), {res['sent']} sent."
            if res.get("held"):
                msg += f" Waiting: {res['held']}."
            if res.get("error"):
                st.error(f"{msg} Delivery failed: {res['error']}")
            else:
                st.success(msg)
    if c2.button("Drop waiting alerts", help="Mark alerts that are waiting as expired."):
        res = call(lambda c: c.clear_alerts())
        if res is not None:
            st.success(f"Dropped {res['cleared']} waiting alert(s).")
    events = call(lambda c: c.alert_history(150)) or []
    if not events:
        st.write("No alerts yet.")
        return
    for e in events:
        when = _when(e["sent_at"] or e["created_at"])
        status = STATUS.get(e["status"], e["status"])
        err = f" · {e['error']}" if e.get("error") and e["status"] != "sent" else ""
        if e["kind"] in ("briefing", "autopilot"):
            with st.expander(f"{ICONS.get(e['kind'], '•')} {e['title']} · {status} · {when}"):
                st.markdown(e["body"] or "")
            continue
        body = f"  \n{e['body']}" if e.get("body") else ""
        link = f" [link]({e['url']})" if e.get("url") else ""
        st.markdown(
            f"{ICONS.get(e['kind'], '•')} {e['title']}{link}{body}  \n"
            f"<small>{when} · {status}{err}</small>",
            unsafe_allow_html=True,
        )


def _settings_tab(kinds: dict[str, Any], models: list[dict[str, Any]]) -> None:
    s = call(lambda c: c.alert_settings())
    if s is None:
        return
    if s.get("last_error"):
        st.error(f"Last delivery failed: {s['last_error']}")
    st.markdown(f"**Discord webhook:** {s['webhook'] or 'not set'}")
    with st.form("alert-settings"):
        url = st.text_input(
            "New Discord webhook link (leave blank to keep the current one)",
            type="password",
            help="In Discord: Server Settings → Integrations → Webhooks → New Webhook → "
            "Copy Webhook URL. Use a private channel only you can read.",
        )
        enabled = st.toggle("Send alerts", value=s["enabled"])
        common = [z for z in TIMEZONES if z in kinds.get("timezones", TIMEZONES)]
        zones = common + [z for z in kinds.get("timezones", []) if z not in common]
        if s["timezone"] not in zones:
            zones.insert(0, s["timezone"])
        tz = st.selectbox(
            "Your time zone",
            zones,
            index=zones.index(s["timezone"]),
            help="Type to search, for example 'Paris' or 'Tokyo'.",
        )
        quiet = st.toggle("Quiet hours", value=bool(s["quiet_start"]))
        c1, c2 = st.columns(2)
        q_start = c1.time_input("From", _hhmm(s["quiet_start"], time(22, 0)))
        q_end = c2.time_input("Until", _hhmm(s["quiet_end"], time(7, 0)))
        st.caption("Alerts raised during quiet hours wait and arrive when they end.")
        per_hour = st.slider("At most this many messages an hour", 1, 30, s["max_per_hour"])
        st.divider()
        brief = st.toggle("Daily briefing", value=s["briefing_enabled"])
        c1, c2 = st.columns(2)
        hour = c1.selectbox(
            "Send it at",
            list(range(24)),
            index=s["briefing_hour"],
            format_func=lambda h: f"{h:02d}:00",
        )
        with c2:
            profile = _model_choice(models, "brief-model", s["briefing_profile_id"])
        weekdays = st.toggle(
            "Weekdays only",
            value=s["briefing_weekdays_only"],
            help="Off = also on Saturdays and Sundays.",
        )
        labels = {x["key"]: x["label"] for x in kinds["briefing_sections"]}
        sections = st.multiselect(
            "Include",
            list(labels),
            default=[k for k in s["briefing_sections"] if k in labels],
            format_func=lambda k: labels[k],
        )
        saved = st.form_submit_button("Save", type="primary")
    if saved:
        body: dict[str, Any] = {
            "enabled": enabled,
            "timezone": tz,
            "max_per_hour": per_hour,
            "briefing_enabled": brief,
            "briefing_hour": hour,
            "briefing_weekdays_only": weekdays,
        }
        if sections:
            body["briefing_sections"] = sections
        else:
            st.warning("Pick at least one briefing section; sections were left as they were.")
        if url.strip():
            body["webhook_url"] = url.strip()
        if quiet:
            body["quiet_start"] = q_start.strftime("%H:%M")
            body["quiet_end"] = q_end.strftime("%H:%M")
        else:
            body["clear_quiet_hours"] = True
        if profile is None:
            body["clear_briefing_profile"] = True
        else:
            body["briefing_profile_id"] = profile
        if call(lambda c: c.update_alert_settings(body)):
            st.success("Saved.")
            st.rerun()
    c1, c2, _ = st.columns([1.3, 1.6, 3])
    test = c1.button("Send a test message", disabled=not s["has_webhook"])
    if test and call(lambda c: c.test_alert()):
        st.success("Sent. Check your Discord channel.")
    remove = s["has_webhook"] and c2.button("Remove webhook", type="tertiary")
    if remove and call(lambda c: c.update_alert_settings({"webhook_url": ""})):
        st.rerun()


def _briefing_tab(models: list[dict[str, Any]]) -> None:
    st.caption("Today's briefing as it would be sent now. Nothing is sent from here.")
    profile = _model_choice(models, "brief-preview-model")
    res = call(lambda c: c.alert_briefing(profile))
    if res:
        st.markdown(res["text"])


def alerts_page() -> None:
    st.title("Alerts")
    guide_button("alerts")
    kinds = call(lambda c: c.alert_kinds())
    models = call(lambda c: c.models()) or []
    if kinds is None:
        return
    rules_tab, history_tab, settings_tab, briefing_tab = st.tabs(
        ["Rules", "History", "Delivery settings", "Daily briefing"]
    )
    with rules_tab:
        _rules_tab(kinds, models)
    with history_tab:
        _history_tab()
    with settings_tab:
        _settings_tab(kinds, models)
    with briefing_tab:
        _briefing_tab(models)
    st.caption(DISCLAIMER)
