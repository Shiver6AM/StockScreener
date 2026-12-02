"""'How to read this' pop-ups and the glossary, fed by guide_content.md."""

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from guide_visuals import visual

import streamlit as st

CONTENT_FILE = Path(__file__).with_name("guide_content.md")
DISCLAIMER = "Personal research tool, not investment advice."
_HEADER = re.compile(r"<!--\s*(section|term):\s*(.+?)\s*-->")


@dataclass(frozen=True)
class Entry:
    kind: str  # section | term
    key: str
    title: str
    body: str
    group: str = ""
    covers: tuple[str, ...] = field(default_factory=tuple)


def parse(text: str) -> dict[str, Entry]:
    entries: dict[str, Entry] = {}
    matches = list(_HEADER.finditer(text))
    for i, m in enumerate(matches):
        parts = [p.strip() for p in m.group(2).split("|")]
        key = parts[0]
        attrs = dict(p.split(":", 1) for p in parts[1:] if ":" in p)
        attrs = {k.strip(): v.strip() for k, v in attrs.items()}
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        covers = tuple(c.strip() for c in attrs.get("covers", "").split(",") if c.strip())
        entries[f"{m.group(1)}:{key}"] = Entry(
            kind=m.group(1),
            key=key,
            title=attrs.get("title", key),
            body=text[m.end() : end].strip(),
            group=attrs.get("group", ""),
            covers=covers,
        )
    return entries


@lru_cache
def entries() -> dict[str, Entry]:
    return parse(CONTENT_FILE.read_text(encoding="utf-8"))


_VISUAL = re.compile(r"^\s*\[\[visual:([a-z0-9_]+)\]\]\s*$", re.MULTILINE)


def visual_keys(body: str) -> list[str]:
    return _VISUAL.findall(body)


def render_body(body: str, key_prefix: str) -> None:
    """Markdown with example charts inserted where [[visual:name]] lines appear."""
    parts = _VISUAL.split(body)
    for i, part in enumerate(parts):
        if i % 2 == 0:
            if part.strip():
                st.markdown(part)
        else:
            fig = visual(part)
            if fig is not None:
                st.plotly_chart(
                    fig,
                    use_container_width=True,
                    key=f"{key_prefix}-{part}-{i}",
                    config={"displayModeBar": False, "staticPlot": True},
                )
                st.caption("Example with made-up data, to show the pattern.")


def section(key: str) -> Entry:
    return entries()[f"section:{key}"]


def terms() -> list[Entry]:
    return [e for e in entries().values() if e.kind == "term"]


# --- "for this stock right now" notes -------------------------------------------------


def _last(series: list[Any] | None) -> float | None:
    for v in reversed(series or []):
        if v is not None:
            return float(v)
    return None


def chart_insights(key: str, chart: dict[str, Any] | None) -> list[str]:
    if not chart or not chart.get("dates"):
        return []
    ind = chart["indicators"]
    close = _last(chart.get("close"))
    notes: list[str] = []
    if key == "chart.price" and close is not None:
        for k, label in (("sma_50", "50-day"), ("sma_200", "200-day")):
            ma = _last(ind.get(k))
            if ma:
                diff = (close / ma - 1) * 100
                side = "above" if diff >= 0 else "below"
                notes.append(f"The last close is **{abs(diff):.1f}% {side}** the {label} average.")
        s50, s200 = _last(ind.get("sma_50")), _last(ind.get("sma_200"))
        if s50 and s200:
            notes.append(
                "The 50-day is **above** the 200-day (medium-term trend stronger)."
                if s50 > s200
                else "The 50-day is **below** the 200-day (medium-term trend weaker)."
            )
        pctb = _last(ind.get("bb_pctb"))
        if pctb is not None:
            where = (
                "near the **upper** Bollinger band"
                if pctb > 0.8
                else "near the **lower** Bollinger band"
                if pctb < 0.2
                else "inside the Bollinger bands"
            )
            notes.append(f"Price is {where} (%B = {pctb:.2f}).")
    elif key == "chart.volume":
        rv = _last(ind.get("rel_volume_20"))
        if rv is not None:
            notes.append(
                f"The latest day traded **{rv:.1f}x** its 20-day average volume"
                + (" (a spike)." if rv >= 2.5 else ".")
            )
    elif key == "chart.rsi":
        rsi = _last(ind.get("rsi_14"))
        if rsi is not None:
            zone = (
                "in the **overbought** zone (above 70)"
                if rsi > 70
                else "in the **oversold** zone (below 30)"
                if rsi < 30
                else "close to the oversold zone (30)"
                if rsi < 40
                else "close to the overbought zone (70)"
                if rsi > 60
                else "in the neutral middle range"
            )
            notes.append(f"RSI is **{rsi:.0f}**: {zone}.")
    elif key == "chart.macd":
        macd, sig, hist = (_last(ind.get(k)) for k in ("macd", "macd_signal", "macd_hist"))
        if macd is not None and sig is not None:
            notes.append(
                f"MACD is **{'above' if macd > sig else 'below'}** its signal line and "
                f"**{'above' if macd > 0 else 'below'}** zero."
            )
        h = [v for v in ind.get("macd_hist", []) if v is not None][-3:]
        if len(h) == 3 and hist is not None:
            growing = abs(h[-1]) > abs(h[0])
            notes.append(
                f"The histogram is **{'growing' if growing else 'shrinking'}** "
                "over the last 3 days."
            )
    return notes


def signal_insights(key: str, sig: dict[str, Any] | None) -> list[str]:
    if not sig:
        return []
    if key == "signals.readings" and sig.get("current"):
        bull = sum(1 for s in sig["current"] if s["score"] >= 0.33)
        bear = sum(1 for s in sig["current"] if s["score"] <= -0.33)
        return [
            f"Of {len(sig['current'])} readings, **{bull} are bullish** and "
            f"**{bear} bearish** (the rest neutral)."
        ]
    if key == "signals.hit_rates" and sig.get("hit_rates"):
        small = [r["label"] for r in sig["hit_rates"] if r["occurrences"] < 10]
        if small:
            return [f"Small samples (<10 occurrences), treat with care: {', '.join(small[:5])}."]
    if key == "signals.events":
        n = len([e for e in sig.get("recent_events", []) if e["signal_type"] != "candle.doji"])
        return [f"**{n}** events in the last 90 days."]
    return []


def fundamentals_insights(data: dict[str, Any] | None) -> list[str]:
    if not data or data.get("status") != "ok":
        return []
    vals = {r["key"]: r for r in data["metrics"] + data["valuation"]}
    notes = []
    pe = vals.get("pe", {})
    if pe.get("own_history_pct") is not None:
        p = pe["own_history_pct"] * 100
        notes.append(
            f"P/E is cheaper than **{100 - p:.0f}%** of its last 5 years ({p:.0f}th percentile)."
        )
    g = vals.get("revenue_growth", {}).get("value")
    if g is not None:
        notes.append(
            f"Revenue is **{'growing' if g >= 0 else 'shrinking'}** "
            f"({g * 100:+.1f}% year over year)."
        )
    return notes


def insiders_insights(data: dict[str, Any] | None) -> list[str]:
    if not data or not data.get("available"):
        return []
    s = data["summary_90d"]
    return [
        f"Last 90 days: **{s['buys']} open-market buys** by {s['buyers']} insider(s) and "
        f"**{s['sells']} sales** ({s['planned_sells']} pre-planned)."
    ]


def earnings_insights(data: dict[str, Any] | None) -> list[str]:
    if not data:
        return []
    notes = []
    if data.get("upcoming"):
        notes.append(f"Next earnings expected **{data['upcoming']['date']}**.")
    surprises = [
        h["surprise_pct"] for h in data.get("history", []) if h["surprise_pct"] is not None
    ]
    if surprises:
        beats = sum(1 for s in surprises if s > 0)
        notes.append(
            f"Beat estimates in **{beats} of the last {len(surprises)}** reported quarters."
        )
    return notes


def score_insights(res: dict[str, Any] | None) -> list[str]:
    if not res:
        return []
    notes = [
        f"Score **{res['composite']:.0f}** → **{res['rating']}**, confidence "
        f"**{res['confidence']}/100** (model: {res['profile']['name']})."
    ]
    cats = [c for c in res.get("categories", []) if c["score"] is not None]
    if cats:
        top = max(cats, key=lambda c: abs(c["points"]))
        notes.append(
            f"The biggest push comes from **{top['label'].lower()}** ({top['points']:+.1f} points)."
        )
    missing = [c["label"].lower() for c in res.get("categories", []) if c["score"] is None]
    if missing:
        notes.append(f"No recent data for: {', '.join(missing)}. That lowers the confidence.")
    if res.get("contributions"):
        c = res["contributions"][0]
        notes.append(f"Largest single signal: **{c['label']}** ({c['points']:+.1f} points).")
    return notes


# --- UI ---------------------------------------------------------------------------------


@st.dialog("How to read this", width="large")
def _show(key: str, notes: list[str], symbol: str | None) -> None:
    entry = section(key)
    st.markdown(f"## {entry.title}")
    if notes:
        st.info(
            ("**" + symbol + " right now:**\n\n" if symbol else "")
            + "\n".join(f"- {n}" for n in notes)
        )
    render_body(entry.body, f"dlg-{key}")
    st.caption(f"{DISCLAIMER} See the **Glossary** page for every indicator and metric.")


def guide_button(
    key: str,
    notes: list[str] | None = None,
    symbol: str | None = None,
    label: str = "ⓘ How to read this",
) -> None:
    if st.button(label, key=f"guide-{key}-{symbol}", type="tertiary"):
        _show(key, notes or [], symbol)


def glossary_page() -> None:
    st.title("Glossary")
    st.caption("Every indicator, event and metric used in StockScreener. " + DISCLAIMER)
    query = st.text_input("Search", placeholder="e.g. RSI, golden cross, P/E").strip().lower()
    groups: dict[str, list[Entry]] = {}
    for t in terms():
        if query and query not in (t.title + " " + t.body).lower():
            continue
        groups.setdefault(t.group or "Other", []).append(t)
    if not groups:
        st.write("No matches.")
    for group in sorted(groups):
        st.subheader(group)
        for t in groups[group]:
            with st.expander(t.title, expanded=bool(query)):
                render_body(t.body, f"term-{t.key}")
    st.divider()
    st.subheader("Chart and page guides")
    for e in entries().values():
        if e.kind == "section" and (not query or query in (e.title + e.body).lower()):
            with st.expander(e.title):
                render_body(e.body, f"sec-{e.key}")
