"""
EGX Constitutional Command Center — Telegram V6
Morning brief + constitutional event alerts.
All sends go through notifications.notification_router → notifications.telegram_sender.
telegram_debounce.json replaced by telegram_delivery SQLite table (exactly-once).
"""
from __future__ import annotations

import json
from pathlib import Path

from presentation.presentation_snapshot import PresentationSnapshot, build_presentation_snapshot
from notifications.notification_router import (
    route as _route,
    MORNING_BRIEF, FIRST_BUY, NEAR_CONSTITUTIONAL,
)
from time_authority import now_cairo as _now_cairo

_BASE = Path(__file__).parent


def _load_eligible() -> list[dict]:
    """Return eligible decisions from production_decision_snapshot.json."""
    p = _BASE / "production_decision_snapshot.json"
    if not p.exists():
        return []
    try:
        return [d for d in json.loads(p.read_text()).get("decisions", []) if d.get("eligible")]
    except Exception:
        return []

# ── Three-section daily brief ─────────────────────────────────────────────────
# The daily message is three lists, in this order:
#   1. أسهم أعطت إشارة دخول  — eligible decisions, with how many sessions ago the
#                              setup registered and how far below entry it sits
#   2. أسهم انتظار           — everything else in the universe, with the reason
#   3. أسهم خرجت من منطقة الدخول — was at/below its entry in the previous saved
#                              snapshot and is above it now
# Section 3 needs the previous snapshot, so the baseline is written to
# brief_state.json after a successful send (see ci/data_files.txt).

_BRIEF_STATE = _BASE / "brief_state.json"

# How many non-holding waiting names are listed before the "و N كمان" tail.
BRIEF_WAIT_OTHERS_CAP = 5


def _load_universe_rows() -> dict[str, dict]:
    """Universe rows keyed by ticker (universe_snapshot.db). Empty on failure."""
    try:
        from universe_snapshot import load_universe_snapshot
        return {r["ticker"]: r for r in load_universe_snapshot()}
    except Exception:
        return {}


def _load_holdings() -> set[str]:
    """Tickers currently held: portfolio snapshot first, then open_positions.json."""
    try:
        from presentation.portfolio_snapshot import build_portfolio_snapshot
        held = build_portfolio_snapshot().held_positions or []
        out = {str(h.get("ticker", "")).strip() for h in held if h.get("ticker")}
        if out:
            return out
    except Exception:
        pass
    try:
        raw = json.loads((_BASE / "open_positions.json").read_text())
        items = raw.values() if isinstance(raw, dict) else raw
        return {str(i.get("ticker", "")).strip() for i in items
                if isinstance(i, dict) and i.get("ticker")}
    except Exception:
        return set()


def _prev_brief_state() -> dict[str, dict]:
    """Previous run's {ticker: {entry, price}} baseline. Empty when absent."""
    try:
        return json.loads(_BRIEF_STATE.read_text()).get("tickers", {}) or {}
    except Exception:
        return {}


def save_brief_state(rows: dict[str, dict] | None = None) -> None:
    """Write this run's baseline for tomorrow's 'left the zone' section."""
    rows = rows if rows is not None else _load_universe_rows()
    payload = {
        "generated_at": _now_cairo().isoformat(),
        "tickers": {
            t: {
                "entry": float(r.get("constitutional_entry_price") or 0),
                "price": float(r.get("current_price") or 0),
            }
            for t, r in rows.items()
        },
    }
    try:
        _BRIEF_STATE.write_text(json.dumps(payload, indent=2))
    except Exception as exc:  # a missing baseline must never block the send
        print(f"[telegram] brief state not saved: {exc}")


def _held_mark(ticker: str, held: set[str]) -> str:
    return "  • من أسهمك" if ticker in held else ""


def _entry_line(d: dict, held: set[str]) -> str:
    """One entry-section line: price, distance below the reference, age."""
    ticker = d["ticker"]
    ep = float(d.get("constitutional_entry_price") or 0)
    cp = float(d.get("current_price") or 0)
    pct = abs((cp - ep) / ep * 100) if ep > 0 else 0.0
    age = d.get("entry_age_sessions")
    age_s = f"{age} جلسة" if isinstance(age, int) else "عمر غير معروف"
    return f"   • {ticker}  {cp:.2f}  —  {pct:.1f}% تحت {ep:.2f}  —  {age_s}{_held_mark(ticker, held)}"


def _wait_reason_ar(r: dict) -> str:
    """Short Arabic reason for a waiting name, built from the numbers themselves."""
    ep = float(r.get("constitutional_entry_price") or 0)
    cp = float(r.get("current_price") or 0)
    r2 = float(r.get("candidate_r2") or 0)
    sc = float(r.get("expected_reward_score") or 0)
    age = r.get("entry_age_sessions")
    live = r.get("entry_reference_live", 1)
    if r2 <= 0:
        return "لسه بره المنطقة (R2 = 0)"
    if ep > 0 and live in (0, False):
        return f"مرجعه قديم ({age} جلسة)" if isinstance(age, int) else "مرجعه قديم"
    if ep > 0 and cp > ep:
        return f"فوق الدخول بـ {(cp - ep) / ep * 100:.1f}%"
    if r2 < 60:
        return f"مستني R2 يوصل 60 (دلوقتي {r2:.1f})"
    if sc < 35:
        return f"مستني السكور يوصل 35 (دلوقتي {sc:.1f})"
    return "مستني تأكيد"


def _left_zone_lines(rows: dict[str, dict], prev: dict[str, dict],
                     held: set[str]) -> list[str]:
    """Names at/below entry in the previous snapshot and above it now."""
    out: list[str] = []
    for ticker, r in rows.items():
        ep = float(r.get("constitutional_entry_price") or 0)
        cp = float(r.get("current_price") or 0)
        p = prev.get(ticker) or {}
        prev_ep = float(p.get("entry") or 0)
        prev_cp = float(p.get("price") or 0)
        if ep <= 0 or cp <= 0 or prev_ep <= 0 or prev_cp <= 0:
            continue
        if prev_cp <= prev_ep and cp > ep:
            pct = (cp - ep) / ep * 100
            out.append(f"   • {ticker}  {cp:.2f}  —  كان تحت {ep:.2f} وطلع فوقه بـ {pct:.1f}%"
                       f"{_held_mark(ticker, held)}")
    return sorted(out)


SEP = "━━━━━━━━━━━━━━━━━━━━━"


def _sign(r: float) -> str:
    """Return '+' prefix for non-negative return values."""
    return "+" if r >= 0 else ""


def _market_icon(status: str) -> str:
    """Return colored circle emoji for market status (OPEN/PRE/CLOSED)."""
    if "OPEN" in status and "PRE" not in status:
        return "🟢"
    if "PRE" in status:
        return "🟡"
    return "⚫"


def _opp_line(e: dict) -> str:
    """Format one constitutional opportunity event as a Telegram message line."""
    etype = "🟢 FIRST BUY" if e["event_type"] == "FIRST_BUY" else "🔵 RE-ACCUM"
    return (
        f"   {etype}  *{e['ticker']}*"
        f"  Entry={e['constitutional_entry_price']:.2f}"
        f"  Now={e['current_price']:.2f}"
        f"  {_sign(e['return_pct'])}{e['return_pct']:.1f}%"
    )


def build_morning_brief(snap: PresentationSnapshot, date_str: str) -> str:
    """Build the Telegram morning brief: three sections, one screen."""
    cairo_t    = _now_cairo().strftime("%H:%M")
    micon      = _market_icon(snap.market_status)
    scan_s     = snap.last_scan_ts[:16].replace("T", " ") if snap.last_scan_ts else "--"
    data_as_of = getattr(snap, "price_data_as_of", "") or scan_s[:10]

    rows     = _load_universe_rows()
    eligible = _load_eligible()
    held     = _load_holdings()
    prev     = _prev_brief_state()

    lines = [
        "🏛 *EGX Constitutional Command Center*",
        f"*{date_str}* | {cairo_t} Cairo | {micon} {snap.market_status}",
        "",
    ]

    # ── 1. Entry signals ──────────────────────────────────────────────────────
    lines.append(f"🟢 *أسهم أعطت إشارة دخول ({len(eligible)})*")
    if eligible:
        for d in sorted(eligible, key=lambda x: -(x.get("constitutional_r2") or 0)):
            lines.append(_entry_line(d, held))
    else:
        lines.append("   مفيش سهم أعطى إشارة دخول النهاردة")
    lines.append("")

    # ── 2. Waiting ────────────────────────────────────────────────────────────
    # His own holdings are never cut by the cap: every waiting holding is shown.
    # The rest is the top five by R2, then a count of the remainder.
    eligible_set = {d["ticker"] for d in eligible}
    waiting = [r for t, r in rows.items() if t not in eligible_set]
    waiting.sort(key=lambda r: -(float(r.get("candidate_r2") or 0)))
    held_waiting = [r for r in waiting if r["ticker"] in held]
    other_waiting = [r for r in waiting if r["ticker"] not in held]
    shown_others = other_waiting[:BRIEF_WAIT_OTHERS_CAP]
    hidden = len(other_waiting) - len(shown_others)

    lines.append(f"⏳ *أسهم انتظار ({len(waiting)})*")
    if waiting:
        for r in held_waiting + shown_others:
            ticker = r["ticker"]
            cp = float(r.get("current_price") or 0)
            lines.append(f"   • {ticker}  {cp:.2f}  —  {_wait_reason_ar(r)}"
                         f"{_held_mark(ticker, held)}")
        if hidden > 0:
            lines.append(f"   و {hidden} كمان")
    else:
        lines.append("   مفيش — كل الأسهم إما إشارة دخول أو مش في التغطية")
    lines.append("")

    # ── 3. Left the entry zone since the last saved snapshot ──────────────────
    left = _left_zone_lines(rows, prev, held)
    lines.append("🔴 *أسهم خرجت من منطقة الدخول*")
    if left:
        lines.extend(left)
    elif not prev:
        # No baseline yet: unknown, which is not the same as none.
        lines.append("   مفيش — أول تشغيل، مفيش مقارنة لسه (يعني مش معروف، مش صفر)")
    else:
        lines.append("   مفيش — مفيش سهم كان تحت الدخول وطلع فوقه")
    lines.append("")

    lines.append(SEP)
    lines.append(f"⏰ {scan_s} | Last Scan | Data As Of: {data_as_of}")

    return "\n".join(lines)


def send_morning_brief(date_str: str, snap: PresentationSnapshot | None = None) -> None:
    """Send constitutional morning brief via the notification router."""
    if snap is None:
        snap = build_presentation_snapshot()
    full_msg = build_morning_brief(snap, date_str)
    from time_authority import today_iso as _today_iso
    _route(MORNING_BRIEF, full_msg, symbol="", event_date=_today_iso())
    # Advance the baseline only after the send went through: a failed send must
    # not make tomorrow's "left the zone" section miss today's move.
    save_brief_state()


def send_alert(event: dict, snap: PresentationSnapshot | None = None) -> None:
    """
    Send a single constitutional event alert (FIRST_BUY or RE_ACCUMULATION).
    Exactly-once per (event_type, ticker, event_date) via telegram_delivery table.
    """
    ticker  = event.get("ticker", "")
    etype   = event.get("event_type", "FIRST_BUY")
    entry   = float(event.get("constitutional_entry_price", 0))
    cur     = float(event.get("current_price", 0))
    ret     = float(event.get("return_pct", 0))
    date_s  = event.get("event_date", "")
    type_l  = "🟢 FIRST BUY" if etype == "FIRST_BUY" else "🔵 RE-ACCUMULATION"
    cairo_t = _now_cairo().strftime("%H:%M Cairo")

    msg = (
        f"⚡ *CONSTITUTIONAL ALERT*\n"
        f"{type_l}  *{ticker}*\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"   Entry Zone: {entry:.2f} EGP\n"
        f"   Current:    {cur:.2f}\n"
        f"   Return:     {_sign(ret)}{ret:.1f}%\n"
        f"   Date:       {date_s}\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"Dashboard: https://shadygad01.github.io/smartlist/\n"
        f"⏰ {cairo_t}"
    )
    _route(FIRST_BUY, msg, symbol=ticker, event_date=date_s or None)
