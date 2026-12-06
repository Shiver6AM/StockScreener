"""Model editor: weights, half-lives, cut-offs and rules, with a live preview and versions."""

import copy
from typing import Any

from common import DISCLAIMER, call, client, rating_text
from guide import guide_button
from ml_ui import ml_section

import streamlit as st
from api_client import ApiError

WEIGHT_HELP = "Relative weight at this level. 0 switches it off."


def _draft_key(profile_id: int) -> str:
    return f"model_draft_{profile_id}"


def _epoch(profile_id: int) -> int:
    """Bumped on discard/save so widgets are rebuilt from the saved settings."""
    return int(st.session_state.get(f"model_epoch_{profile_id}", 0))


def _reset(profile_id: int) -> None:
    st.session_state.pop(_draft_key(profile_id), None)
    st.session_state[f"model_epoch_{profile_id}"] = _epoch(profile_id) + 1


def _filled(config: dict[str, Any], catalog: dict[str, Any]) -> dict[str, Any]:
    """A deep copy with every category and group present (missing ones get weight 1)."""
    cfg = copy.deepcopy(config)
    cats = cfg.setdefault("categories", {})
    for cat in catalog["categories"]:
        cc = cats.setdefault(cat["key"], {"weight": 0.0, "groups": {}})
        groups = cc.setdefault("groups", {})
        for g in catalog["groups"]:
            if g["category"] == cat["key"]:
                groups.setdefault(g["key"], {"weight": 1.0, "signals": {}, "half_life_days": None})
                groups[g["key"]].setdefault("signals", {})
    cfg.setdefault("news", {"source_weights": {}, "author_weights": {}})
    # versions saved before indicator settings existed use the defaults
    tech = cfg.setdefault("technicals", {})
    for s in catalog.get("technical_settings", []):
        tech.setdefault(s["key"], s["default"])
    return cfg


def models_page() -> None:
    st.title("Models")
    st.caption(
        "A model decides how much each kind of evidence counts towards a stock's rating. "
        "Saving creates a new version; old versions are kept."
    )
    guide_button("models.editor", [], None, label="ⓘ How to edit a model")
    models = call(lambda c: c.models()) or []
    catalog = call(lambda c: c.model_catalog())
    if not models or not catalog:
        return
    ids = [m["id"] for m in models]
    current = st.session_state.get("profile_id")
    c1, c2, c3 = st.columns([4, 2, 2])
    model = c1.selectbox(
        "Model",
        models,
        index=ids.index(current) if current in ids else 0,
        format_func=lambda m: f"{m['name']} (version {m['version']})",
    )
    st.session_state["profile_id"] = model["id"]
    pid = model["id"]
    _new_model_popover(c2, model, catalog)
    with c3.popover("Archive"):
        st.write(f"Hide **{model['name']}**? Its versions and stored scores are kept.")
        if st.button("Archive this model", disabled=len(models) < 2) and _archive(pid):
            st.session_state.pop("profile_id", None)
            st.rerun()
    st.caption(
        f"Version {model['version']} · saved {str(model['saved_at'])[:16].replace('T', ' ')}"
        + (f" · {model['note']}" if model.get("note") else "")
    )

    dk = _draft_key(pid)
    if dk not in st.session_state:
        st.session_state[dk] = _filled(model["config"], catalog)
    draft: dict[str, Any] = st.session_state[dk]
    ep = _epoch(pid)

    if draft.get("ml"):
        # A3: a trained model; weights, news weights and indicator settings don't apply (the
        # trees learned from the readings as they are), only the ratings and rules do
        ml_tabs = st.tabs(["🌳 Machine-learning model", "🎚️ Ratings & rules", "🕘 Versions"])
        with ml_tabs[0]:
            ml_section(draft["ml"])
            st.caption(
                "Its weights aren't used and can't be edited. To change what it learned, "
                'retrain it on the Optimizer page (tick "Machine-learning model").'
            )
        with ml_tabs[1]:
            _rules_tab(draft, pid, ep)
        with ml_tabs[2]:
            _versions_tab(model)
    else:
        _weight_tabs(draft, catalog, pid, ep, model)
    _save_section(model, draft, catalog, pid, ep)


def _weight_tabs(
    draft: dict[str, Any], catalog: dict[str, Any], pid: int, ep: int, model: dict[str, Any]
) -> None:
    tabs = st.tabs(
        ["⚖️ Weights", "📰 News sources", "🎚️ Ratings & rules", "📈 Indicators", "🕘 Versions"]
    )
    with tabs[0]:
        _weights_tab(draft, catalog, pid, ep)
    with tabs[1]:
        _news_tab(draft, catalog, pid, ep)
    with tabs[2]:
        _rules_tab(draft, pid, ep)
    with tabs[3]:
        _indicators_tab(draft, catalog, pid, ep)
    with tabs[4]:
        _versions_tab(model)


def _save_section(
    model: dict[str, Any], draft: dict[str, Any], catalog: dict[str, Any], pid: int, ep: int
) -> None:
    changed = _filled(model["config"], catalog) != draft
    st.divider()
    _preview(draft, pid, changed)
    st.divider()
    with st.form(f"save_{pid}_{ep}"):
        note = st.text_input(
            "What changed? (optional)", placeholder="e.g. less weight on news, RSI off"
        )
        b1, b2 = st.columns(2)
        save = b1.form_submit_button(
            f"Save as version {model['version'] + 1}", type="primary", disabled=not changed
        )
        discard = b2.form_submit_button("Discard changes", disabled=not changed)
    if save:
        saved = call(lambda c: c.save_model_version(pid, draft, note or None))
        if saved:
            _reset(pid)
            st.success(
                f"Saved version {saved['version']}. Screener scores update in a few minutes."
            )
            st.rerun()
    if discard:
        _reset(pid)
        st.rerun()
    if not changed:
        st.caption("No unsaved changes.")
    st.caption(DISCLAIMER)


def _archive(profile_id: int) -> bool:
    try:
        client().archive_model(profile_id)
    except ApiError as exc:
        st.error(exc.detail)
        return False
    return True


def _new_model_popover(col: Any, model: dict[str, Any], catalog: dict[str, Any]) -> None:
    with col.popover("New model"), st.form("new_model", clear_on_submit=True):
        name = st.text_input("Name", placeholder="e.g. Value + momentum")
        start = st.radio(
            "Start from",
            ["this", *catalog["defaults"]],
            format_func=lambda k: (
                f"This model ({model['name']})"
                if k == "this"
                else f"Starting settings: {catalog['defaults'][k]['name']}"
            ),
        )
        if st.form_submit_button("Create") and name.strip():
            body: dict[str, Any] = {"name": name.strip()}
            if start == "this":
                body["copy_from_profile_id"] = model["id"]
            else:
                body["config"] = catalog["defaults"][start]["config"]
            created = call(lambda c: c.create_model(body))
            if created:
                st.session_state["profile_id"] = created["id"]
                st.rerun()


def _weights_tab(draft: dict[str, Any], catalog: dict[str, Any], pid: int, ep: int) -> None:
    signals_by_group: dict[str, list[dict[str, Any]]] = {}
    for s in catalog["signals"]:
        signals_by_group.setdefault(s["group"], []).append(s)
    cats = draft["categories"]
    st.subheader("Categories")
    cols = st.columns(len(catalog["categories"]))
    for col, cat in zip(cols, catalog["categories"], strict=True):
        cats[cat["key"]]["weight"] = col.slider(
            cat["label"],
            0.0,
            1.0,
            float(cats[cat["key"]]["weight"]),
            0.05,
            key=f"w_{pid}_{ep}_{cat['key']}",
            help=WEIGHT_HELP,
        )
    total = sum(cats[c["key"]]["weight"] for c in catalog["categories"]) or 1
    st.caption(
        "Share of the score: "
        + " · ".join(
            f"{c['label']} {cats[c['key']]['weight'] / total * 100:.0f}%"
            for c in catalog["categories"]
        )
    )
    for cat in catalog["categories"]:
        cc = cats[cat["key"]]
        st.subheader(cat["label"])
        if cc["weight"] == 0:
            st.caption("Switched off (weight 0).")
            continue
        for g in [g for g in catalog["groups"] if g["category"] == cat["key"]]:
            gc = cc["groups"][g["key"]]
            with st.expander(f"{g['label']}: weight {gc['weight']:.2f}"):
                st.caption(g["description"])
                a, b = st.columns(2)
                gc["weight"] = a.slider(
                    "Group weight",
                    0.0,
                    3.0,
                    float(gc["weight"]),
                    0.1,
                    key=f"g_{pid}_{ep}_{g['key']}",
                    help=WEIGHT_HELP,
                )
                if g["kind"] == "event" or g["key"] == "sentiment":
                    hl = b.number_input(
                        "Half-life (days)",
                        min_value=0.5,
                        max_value=730.0,
                        value=float(gc.get("half_life_days") or 5.0),
                        step=0.5,
                        key=f"hl_{pid}_{ep}_{g['key']}",
                        help="Days until an event or article has lost half its effect.",
                    )
                    gc["half_life_days"] = hl
                for s in signals_by_group.get(g["key"], []):
                    gc["signals"][s["signal_type"]] = st.slider(
                        s["label"],
                        0.0,
                        3.0,
                        float(gc["signals"].get(s["signal_type"], 1.0)),
                        0.1,
                        key=f"s_{pid}_{ep}_{s['signal_type']}",
                    )
                # keep the stored config small: weight 1 is the default
                gc["signals"] = {k: v for k, v in gc["signals"].items() if v != 1.0}


def _news_tab(draft: dict[str, Any], catalog: dict[str, Any], pid: int, ep: int) -> None:
    st.caption(
        "Boost or mute news outlets and writers **for this model only**. Leave a value as "
        "'shared' to use the weight set on the News sources page."
    )
    nw = draft["news"]
    st.subheader("Outlets")
    rows = []
    for s in catalog["sources"]:
        override = nw["source_weights"].get(str(s["id"]))
        rows.append(
            {
                "id": s["id"],
                "Outlet": s["name"],
                "Shared weight": s["weight"],
                "This model": override,
            }
        )
    edited = st.data_editor(
        rows,
        key=f"src_{pid}_{ep}",
        hide_index=True,
        use_container_width=True,
        disabled=["id", "Outlet", "Shared weight"],
        column_config={
            "id": None,
            "This model": st.column_config.NumberColumn(
                min_value=0.0,
                max_value=10.0,
                step=0.1,
                help="Empty = use the shared weight. 0 = mute for this model.",
            ),
        },
    )
    nw["source_weights"] = {
        str(r["id"]): float(r["This model"]) for r in edited if r["This model"] is not None
    }
    st.subheader("Writers")
    authors = catalog["authors"]
    if not authors:
        st.caption("No writers recorded yet (they appear as articles come in).")
        return
    query = st.text_input("Find a writer", key=f"aq_{pid}_{ep}")
    shown = [
        a
        for a in authors
        if not query or query.lower() in a["name"].lower() or str(a["id"]) in nw["author_weights"]
    ][:200]
    arows = [
        {
            "id": a["id"],
            "Writer": a["name"],
            "Outlet": a["source"],
            "Shared": "muted" if a["muted"] else f"{a['weight']:.1f}",
            "This model": nw["author_weights"].get(str(a["id"])),
        }
        for a in shown
    ]
    aedited = st.data_editor(
        arows,
        key=f"auth_{pid}_{ep}_{query}",
        hide_index=True,
        use_container_width=True,
        disabled=["id", "Writer", "Outlet", "Shared"],
        column_config={
            "id": None,
            "This model": st.column_config.NumberColumn(min_value=0.0, max_value=10.0, step=0.1),
        },
    )
    shown_ids = {str(a["id"]) for a in shown}
    kept = {k: v for k, v in nw["author_weights"].items() if k not in shown_ids}
    kept.update(
        {str(r["id"]): float(r["This model"]) for r in aedited if r["This model"] is not None}
    )
    nw["author_weights"] = kept


def _rules_tab(draft: dict[str, Any], pid: int, ep: int) -> None:
    t = draft.setdefault("thresholds", {})
    st.subheader("Rating cut-offs (score 0-100)")
    c = st.columns(4)
    t["strong_sell"] = c[0].number_input(
        "Strong Sell at or below",
        0.0,
        100.0,
        float(t.get("strong_sell", 30)),
        1.0,
        key=f"t1_{pid}_{ep}",
    )
    t["sell"] = c[1].number_input(
        "Sell at or below", 0.0, 100.0, float(t.get("sell", 42)), 1.0, key=f"t2_{pid}_{ep}"
    )
    t["buy"] = c[2].number_input(
        "Buy at or above", 0.0, 100.0, float(t.get("buy", 58)), 1.0, key=f"t3_{pid}_{ep}"
    )
    t["strong_buy"] = c[3].number_input(
        "Strong Buy at or above",
        0.0,
        100.0,
        float(t.get("strong_buy", 70)),
        1.0,
        key=f"t4_{pid}_{ep}",
    )
    if not t["strong_sell"] <= t["sell"] < t["buy"] <= t["strong_buy"]:
        st.error("Cut-offs must go up: Strong Sell ≤ Sell < Buy ≤ Strong Buy.")
    r = draft.setdefault("rules", {})
    st.subheader("Rules")
    r["earnings_blackout_days"] = int(
        st.number_input(
            "No Buy within this many days before earnings (0 = off)",
            0,
            30,
            int(r.get("earnings_blackout_days", 0)),
            key=f"r1_{pid}_{ep}",
        )
    )
    r["min_avg_dollar_volume_usd"] = (
        st.number_input(
            "Rate Hold if it trades less than this many million USD a day (0 = off)",
            0.0,
            1000.0,
            float(r.get("min_avg_dollar_volume_usd", 0)) / 1e6,
            0.5,
            key=f"r2_{pid}_{ep}",
        )
        * 1e6
    )
    r["min_confidence"] = int(
        st.slider(
            "Rate Hold if confidence is below (0 = off)",
            0,
            100,
            int(r.get("min_confidence", 0)),
            key=f"r3_{pid}_{ep}",
        )
    )
    f = draft.setdefault("freshness", {})
    st.subheader("Ignore readings older than (days)")
    c = st.columns(4)
    f["technical_days"] = int(
        c[0].number_input("Technical", 1, 60, int(f.get("technical_days", 7)), key=f"f1_{pid}_{ep}")
    )
    f["fundamental_days"] = int(
        c[1].number_input(
            "Fundamental", 1, 400, int(f.get("fundamental_days", 14)), key=f"f2_{pid}_{ep}"
        )
    )
    f["news_days"] = int(
        c[2].number_input("News", 1, 60, int(f.get("news_days", 14)), key=f"f3_{pid}_{ep}")
    )
    f["social_days"] = int(
        c[3].number_input("Social", 1, 60, int(f.get("social_days", 5)), key=f"f4_{pid}_{ep}")
    )


def _indicators_tab(draft: dict[str, Any], catalog: dict[str, Any], pid: int, ep: int) -> None:
    rows = catalog.get("technical_settings") or []
    tech = draft.setdefault("technicals", {})
    st.caption(
        "Lengths and thresholds the technical signals are computed with. The defaults are the "
        "usual textbook settings. The optimizer's deep search can try others for you. With "
        "settings other than the defaults, this model's scores take a little longer: its "
        "technical signals are recomputed from prices instead of read from the nightly ones."
    )
    guide_button("models.indicators", [], None, label="ⓘ About indicator settings")
    cols = st.columns(2)
    for i, s in enumerate(rows):
        col = cols[i % 2]
        cur = tech.get(s["key"], s["default"])
        label = s["label"] + ("" if cur == s["default"] else f" · default {s['default']}")
        if s["kind"] == "float":
            tech[s["key"]] = float(
                col.number_input(
                    label,
                    float(s["min"]),
                    float(s["max"]),
                    float(cur),
                    0.005 if s["max"] <= 1 else 0.1,
                    format="%.3f" if s["max"] <= 1 else "%.1f",
                    key=f"ti_{s['key']}_{pid}_{ep}",
                )
            )
        else:
            tech[s["key"]] = int(
                col.number_input(
                    label,
                    int(s["min"]),
                    int(s["max"]),
                    int(cur),
                    1,
                    key=f"ti_{s['key']}_{pid}_{ep}",
                )
            )
    if tech.get("macd_fast", 12) >= tech.get("macd_slow", 26):
        st.error("The MACD fast average must be shorter than the slow one.")
    if tech.get("sma_long", 200) <= 50:
        st.error("The long moving average must be longer than 50 days.")
    if st.button("Back to the defaults", key=f"ti_reset_{pid}_{ep}"):
        for s in rows:
            tech[s["key"]] = s["default"]
        st.session_state[f"model_epoch_{pid}"] = ep + 1
        st.rerun()


def _versions_tab(model: dict[str, Any]) -> None:
    pid = model["id"]
    versions = call(lambda c: c.model_versions(pid)) or []
    st.dataframe(
        [
            {
                "Version": v["version"],
                "Saved": str(v["saved_at"])[:16].replace("T", " "),
                "Note": v["note"] or "",
            }
            for v in versions
        ],
        hide_index=True,
        use_container_width=True,
    )
    if len(versions) < 2:
        st.caption("Save a change to start a version history.")
        return
    by_label = {f"Version {v['version']}": v for v in versions}
    labels = list(by_label)
    c1, c2 = st.columns(2)
    a = c1.selectbox("Compare", labels, index=1, key=f"cmp_a_{pid}")
    b = c2.selectbox("with", labels, index=0, key=f"cmp_b_{pid}")
    if a != b:
        diff = call(lambda c: c.compare_versions(by_label[a]["id"], by_label[b]["id"]))
        if diff:
            if diff["changes"]:
                st.dataframe(
                    [{"Setting": d["setting"], a: d["a"], b: d["b"]} for d in diff["changes"]],
                    hide_index=True,
                    use_container_width=True,
                )
            else:
                st.write("Same settings.")
    target = by_label[a]
    if target["version"] != model["version"] and st.button(
        f"Roll back to {a}", help="Saves its settings as a new version; nothing is deleted."
    ):
        done = call(lambda c: c.rollback_model(pid, target["id"]))
        if done:
            _reset(pid)
            st.rerun()


def _preview(draft: dict[str, Any], pid: int, changed: bool) -> None:
    st.subheader("Preview on your watchlist")
    live = st.toggle(
        "Update as I change settings",
        value=True,
        key=f"live_{pid}",
        help="Turn off if it feels slow with a long watchlist.",
    )
    if not live and not st.button("Update preview"):
        return
    res = call(lambda c: c.preview_model(draft, pid))
    if not res:
        return
    if not res["rows"]:
        st.info("Add stocks to a watchlist to preview scores here.")
        return
    st.dataframe(
        [
            {
                "Symbol": r["symbol"],
                "New score": r["composite"],
                "New rating": rating_text(r["rating"]),
                "Saved score": r["saved_composite"],
                "Saved rating": rating_text(r["saved_rating"]) if r["saved_rating"] else "",
                "Change": (
                    None
                    if r["saved_composite"] is None
                    else round(r["composite"] - r["saved_composite"], 1)
                ),
                "Conf.": r["confidence"],
                "Top driver": r["top_driver"] or "",
            }
            for r in res["rows"]
        ],
        hide_index=True,
        use_container_width=True,
        column_config={
            "New score": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f"),
            "Saved score": st.column_config.NumberColumn(format="%.0f"),
            "Change": st.column_config.NumberColumn(format="%+.1f"),
        },
    )
    if not changed:
        st.caption("No unsaved changes, so new and saved are the same.")
