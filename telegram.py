"""
EGX Constitutional Command Center — Telegram V6
Morning brief + constitutional event alerts.
All sends go through notifications.notification_router → notifications.telegram_sender.
telegram_debounce.json replaced by telegram_delivery SQLite table (exactly-once).
"""
from __future__ import annotations

import json
import re
from datetime import date as _date, timedelta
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
    """Tickers he holds, from the repo-owned holdings file.

    Raises HoldingsUnavailable rather than falling back to any other book: the
    brief used to mark names from a portfolio snapshot frozen on 2026-06-21,
    which marked ten names he does not own and missed three he does.
    """
    from holdings import load_holdings_set
    return load_holdings_set()


def _prev_brief_state() -> dict[str, dict]:
    """Previous run's {ticker: {entry, price}} baseline. Empty when absent."""
    try:
        data = json.loads(_BRIEF_STATE.read_text()).get("tickers", {}) or {}
        return {_ticker(k): v for k, v in data.items()}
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


_AR_WEEKDAYS = ("الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد")
_AR_MONTHS = ("يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
              "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر")


def _ticker(raw: str) -> str:
    """Display ticker: the .CA exchange suffix stays out of the message."""
    t = str(raw or "").strip().upper()
    return t[:-3] if t.endswith(".CA") else t


def _iso_date(value: str) -> _date | None:
    """Parse the leading yyyy-mm-dd of a date or timestamp string."""
    try:
        return _date.fromisoformat(str(value)[:10])
    except Exception:
        return None


def _ar_day_month(d: _date) -> str:
    """'7 ديسمبر' — day number and Arabic month, no weekday."""
    return f"{d.day} {_AR_MONTHS[d.month - 1]}"


def _ar_full_date(value: str) -> str:
    """'الثلاثاء 8 ديسمبر' from an ISO date; the raw string when it will not parse."""
    d = _iso_date(value)
    return f"{_AR_WEEKDAYS[d.weekday()]} {_ar_day_month(d)}" if d else str(value)


def _ar_market_status(status: str) -> str:
    """Arabic market line, no emoji: 'قبل الافتتاح — يفتح 10:00'."""
    s = status or ""
    m = re.search(r"opens?\s+(\d{1,2}:\d{2})", s)
    if "PRE" in s:
        return f"قبل الافتتاح — يفتح {m.group(1)}" if m else "قبل الافتتاح"
    if "OPEN" in s:
        return "السوق شغال"
    if "WEEKEND" in s.upper():
        return "السوق مقفول — إجازة"
    return "السوق مقفول"


def _price_session_date(snap) -> str:
    """The session the prices come from, in Arabic ('7 ديسمبر').

    A pre-market scan carries the previous session's close, and a scan on a
    closed day (weekend or holiday) carries the last session that traded, so
    price_data_as_of (the scan date) would misdate every price in the message.
    Resolve to the most recent EGX trading day: the label must never name a day
    the market did not trade.
    """
    d = _iso_date(getattr(snap, "price_data_as_of", "") or getattr(snap, "market_date", ""))
    if d is None:
        return ""
    if "PRE" in (getattr(snap, "market_status", "") or ""):
        d -= timedelta(days=1)
    try:
        from time_authority import most_recent_trading_day
        d = most_recent_trading_day(d)
    except Exception:
        while d.weekday() in (4, 5):  # EGX trades Sunday to Thursday
            d -= timedelta(days=1)
    return _ar_day_month(d)


def _held_mark(ticker: str, held: set[str]) -> str:
    """Inline marker for one of his holdings, or an empty string."""
    return "من أسهمك " if ticker in held else ""


def _entry_line(d: dict, held: set[str]) -> str:
    """One entry-section line: ticker, price, percent below entry, age."""
    ticker = d["ticker"]
    ep = float(d.get("constitutional_entry_price") or 0)
    cp = float(d.get("current_price") or 0)
    pct = abs((cp - ep) / ep * 100) if ep > 0 else 0.0
    age = d.get("entry_age_sessions")
    age_s = f"{age} جلسة" if isinstance(age, int) else "عمر غير معروف"
    return f"• {ticker} {cp:.2f} — {_held_mark(ticker, held)}{pct:.1f}% تحت الدخول — {age_s}"


def _wait_reason_ar(r: dict) -> str:
    """Short Arabic reason for a waiting name, built from the numbers themselves."""
    ep = float(r.get("constitutional_entry_price") or 0)
    cp = float(r.get("current_price") or 0)
    r2 = float(r.get("candidate_r2") or 0)
    sc = float(r.get("expected_reward_score") or 0)
    age = r.get("entry_age_sessions")
    live = r.get("entry_reference_live", 1)
    if r2 <= 0:
        return "بره المنطقة"
    if ep > 0 and live in (0, False):
        return f"مرجعه قديم ({age} جلسة)" if isinstance(age, int) else "مرجعه قديم"
    if ep > 0 and cp > ep:
        return f"فوق الدخول {(cp - ep) / ep * 100:.1f}%"
    if r2 < 60:
        return f"R2 {r2:.1f} من 60"
    if sc < 35:
        return f"سكور {sc:.1f} من 35"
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
            t = _ticker(ticker)
            out.append(f"• {t} {cp:.2f} — كان تحت {ep:.2f} وطلع فوقه بـ {pct:.1f}%"
                       f"{' — ' + _held_mark(t, held).strip() if _held_mark(t, held) else ''}")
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



# ── Valuation note and withheld names ─────────────────────────────────────────
# The brief used to carry no valuation data at all, so a name the model could
# not value simply vanished from it, which reads exactly like a name that does
# not exist. Two additions fix that: one line saying the model was rebuilt and
# what moved most, and one line per withheld name saying why, with the numbers.

_VALUATION_DB = _BASE / "valuation.db"

# Below this, a move is noise rather than news.
_NOTE_MIN_MOVE_PCT = 1.0
_NOTE_MAX_NAMES    = 3


def _held_not_signalled_line(row: dict) -> str:
    """One line for a holding the pass looked at and did not put in the signals.

    Not an exclusion and not an error: it was judged, it did not qualify, and
    saying so is the difference between "we looked at it" and "we forgot you
    own it". Wording is the user's: مش داخل الإشارات, then the numbers.
    """
    ticker = _ticker(row.get("ticker") or "")
    if row.get("unmonitored"):
        return f"• {ticker} — من أسهمك، مش متغطي: {row.get('reason') or '?'}"
    price = row.get("current_price")
    price_txt = f"{float(price):.2f}" if price is not None else "?"
    r2 = row.get("candidate_r2")
    if r2 is not None:
        from constitutional_gate import CONST_R2_MIN
        return (
            f"• {ticker} {price_txt} — من أسهمك، مش داخل الإشارات: "
            f"R² {float(r2):.0f} من {int(CONST_R2_MIN)}"
        )
    return f"• {ticker} {price_txt} — من أسهمك، مش داخل الإشارات"


def _valuation_panel_line(status_path=None) -> str:
    """One Arabic line when the valuation prices stop before the last session.

    The fair values in this message are computed on the price panel. A panel
    that is a session behind must say so in the message itself: a number
    presented as current when it is not is exactly the failure this line exists
    to prevent, and silence reads the same as "current".
    """
    try:
        from valuation.price_panel import load_status
        status = load_status(status_path) if status_path else load_status()
    except Exception:
        return ""
    if not isinstance(status, dict) or not status.get("behind"):
        return ""
    last = status.get("panel_last_session") or "?"
    missing = status.get("missing_sessions") or []
    n = len(missing)
    return (
        f"التقييم مبني على أسعار {last}، ناقص {n} جلسة "
        f"({missing[0] if missing else '?'}) — مش آخر جلسة"
    )


def _valuation_note_line(db_path=None) -> str:
    """One Arabic line naming the biggest fair-value moves since the last run.

    Empty when there is no earlier run to compare against: the note claims the
    model was rebuilt and names what moved, and neither claim is available on
    a first run.
    """
    import sqlite3
    path = db_path or _VALUATION_DB
    try:
        conn = sqlite3.connect(str(path))
    except Exception:
        return ""
    try:
        dates = [r[0] for r in conn.execute(
            "SELECT DISTINCT date FROM valuation_history ORDER BY date DESC LIMIT 2"
        )]
        if len(dates) < 2:
            return ""
        today, prev = dates[0], dates[1]
        cur = {r[0]: r[1] for r in conn.execute(
            "SELECT ticker, fair_value FROM valuation_history WHERE date=?", (today,)
        )}
        old = {r[0]: r[1] for r in conn.execute(
            "SELECT ticker, fair_value FROM valuation_history WHERE date=?", (prev,)
        )}
    except Exception:
        return ""
    finally:
        conn.close()

    moves = []
    for t, v in cur.items():
        o = old.get(t)
        if not v or not o or o <= 0:
            continue
        pct = (v / o - 1.0) * 100.0
        if abs(pct) >= _NOTE_MIN_MOVE_PCT:
            moves.append((abs(pct), t, v, o))
    if not moves:
        return ""
    moves.sort(reverse=True)
    parts = []
    for _pct, t, v, o in moves[:_NOTE_MAX_NAMES]:
        parts.append(f"{_ticker(t)} {v:.2f} (كان {o:.2f})")
    return "الموديل اتبنى من جديد النهاردة — أكتر اللي اتحركوا: " + "، ".join(parts)


def _withheld_reason_ar(reason: str) -> str:
    """Turn a stored withhold reason into one short Arabic line.

    The stored form is "<code>|<detail>", and the detail carries the model
    values. Naming those numbers is the point: "withheld" alone tells a reader
    a number exists without telling them the two answers disagreed.
    """
    code, _, detail = (reason or "").partition("|")
    detail = detail.strip()

    nums, floor = [], None
    for token in detail.split():
        if token.startswith("floor="):
            vals = [x for x in token[6:].split(",") if x]
            if vals:
                floor = vals[0]
                nums.extend(vals)
        elif "=" in token:
            nums.append(token.split("=", 1)[1])

    if code == "only_one_model":
        used = nums[0] if nums else ""
        if floor:
            try:
                hi = max(float(x) for x in nums)
                lo = min(float(x) for x in nums)
                gap = hi / lo if lo > 0 else None
            except ValueError:
                gap = None
            gap_txt = f"، الفرق {gap:.1f} مرة" if gap else ""
            return (f"محجوب: نموذج واحد فقط يعطي قيمة {used}، "
                    f"وقيمة بدون نمو {floor}{gap_txt}")
        return f"محجوب: نموذج واحد فقط يعطي قيمة {used}"
    if code == "no_usable_model":
        return "محجوب: مفيش نموذج طلع قيمة صالحة"
    if code == "stale_statements":
        year = detail.split("=", 1)[1] if "=" in detail else ""
        return f"محجوب: آخر قوائم مالية {year}، قديمة" if year else "محجوب: آخر قوائم مالية قديمة"
    if code in ("no_core_data", "no_financials"):
        return "محجوب: بيانات مالية غير كافية"
    return "محجوب: مفيش قيمة منشورة"


def _withheld_lines(rows: dict, db_path=None) -> list:
    """One Arabic line per name the model could not value, and why.

    Two sources, because there are two ways a name ends up without a value:
    the suppression list (a standing decision that the inputs cannot support a
    claim) and the withhold reasons the engine now records per run.
    """
    import sqlite3
    out = []
    seen = set()

    try:
        from valuation.suppression import SUPPRESSED
        for ticker, sup in SUPPRESSED.items():
            t = _ticker(ticker)
            price = float((rows.get(t) or {}).get("current_price") or 0)
            head = f"• {t} {price:.2f} — " if price else f"• {t} — "
            out.append(head + sup.short_ar)
            seen.add(t)
    except Exception:
        pass

    path = db_path or _VALUATION_DB
    try:
        conn = sqlite3.connect(str(path))
        try:
            latest = conn.execute(
                "SELECT MAX(valuation_date) FROM valuation_model_status WHERE model='withheld'"
            ).fetchone()
            latest = latest[0] if latest else None
            recorded = list(conn.execute(
                "SELECT ticker, reason FROM valuation_model_status "
                "WHERE model='withheld' AND valuation_date=? ORDER BY ticker",
                (latest,),
            )) if latest else []
        finally:
            conn.close()
    except Exception:
        recorded = []

    for ticker, reason in recorded:
        t = _ticker(ticker)
        if t in seen:
            continue
        price = float((rows.get(t) or {}).get("current_price") or 0)
        head = f"• {t} {price:.2f} — " if price else f"• {t} — "
        out.append(head + _withheld_reason_ar(reason))
        seen.add(t)
    return out


def build_morning_brief(snap: PresentationSnapshot, date_str: str) -> str:
    """Build the Telegram morning brief: three sections, one screen, Arabic only."""
    scan_d     = _iso_date(snap.last_scan_ts)
    scan_hm    = snap.last_scan_ts[11:16] if snap.last_scan_ts else "--:--"
    session_ar = _price_session_date(snap)

    rows     = {_ticker(k): v for k, v in _load_universe_rows().items()}
    eligible = _load_eligible()
    holdings_missing = False
    try:
        held = {_ticker(t) for t in _load_holdings()}
    except Exception as exc:                     # no book: no marks, and say so
        held = set()
        holdings_missing = True
        print(f"[telegram] holdings unavailable, no held marks: {exc}")
    prev     = _prev_brief_state()

    # His book's own pass. The artifact is written by a pipeline step; nothing
    # here fetches, because a network call inside the message build is how a
    # brief gets slow and then missing. A pass that did not run, or that ran on
    # an older session, is said out loud: silence and "no signals" look the same
    # to the reader and only one of them is true.
    portfolio_note = ""
    portfolio_entries: list[dict] = []
    portfolio_excluded: list[dict] = []
    try:
        import portfolio_signals as _psig
        from valuation.price_panel import expected_last_session as _expected_session
        expected_session = _expected_session().isoformat()
        doc = _psig.load_signals()
        state = _psig.freshness(doc, expected_session)
        if state == _psig.FRESH_OK:
            portfolio_entries = _psig.entries_for_brief(doc, expected_session)
            portfolio_excluded = _psig.held_not_signalled(doc, expected_session, held=held)
        elif state == _psig.FRESH_STALE:
            got = (doc or {}).get("session") or "?"
            portfolio_note = f"أسهمك بره التغطية: الباص على جلسة {got}، مش الجلسة الأخيرة"
        else:
            portfolio_note = "أسهمك بره التغطية: الباص مشغّلش النهاردة"
    except Exception as exc:
        portfolio_note = "أسهمك بره التغطية: الباص مشغّلش النهاردة"
        print(f"[telegram] portfolio pass unavailable: {exc}")

    lines = [
        f"*سمارت ليست — {_ar_full_date(date_str)}*",
        _ar_market_status(snap.market_status),
        "",
    ]

    note = _valuation_note_line()
    if note:
        lines.append(note)
        lines.append("")

    panel_note = _valuation_panel_line()
    if panel_note:
        lines.append(panel_note)
        lines.append("")

    # ── 1. Entry signals ──────────────────────────────────────────────────────
    lines.append(f"*أسهم أعطت إشارة دخول ({len(eligible) + len(portfolio_entries)})*")
    if eligible or portfolio_entries:
        for d in sorted(eligible, key=lambda x: -(x.get("constitutional_r2") or 0)):
            lines.append(_entry_line({**d, "ticker": _ticker(d["ticker"])}, held))
        for r in sorted(portfolio_entries, key=lambda x: -(x.get("candidate_r2") or 0)):
            lines.append(_entry_line({**r, "ticker": _ticker(r["ticker"])}, held))
    else:
        lines.append("مفيش سهم أعطى إشارة دخول النهاردة")
    if portfolio_note:
        lines.append(portfolio_note)
    for row in portfolio_excluded:
        lines.append(_held_not_signalled_line(row))

    # Coverage belongs in the run log, not in the message, and it has to be
    # computed after the blocks above: a name with a row of its own is
    # accounted for even when that row says it did not qualify, and only a name
    # with no row anywhere is unaccounted. Printing it before those blocks is
    # what let "outside it: CSAG, IRON, PHAR" sit beside marks for two of the
    # three and read as if the third had simply been forgotten.
    try:
        from config.scanner_config import get_constitutional_universe as _universe
        covered = {_ticker(t) for t in _universe()}
        outside = sorted(held - covered)
        shown = {_ticker(r.get("ticker") or "") for r in portfolio_entries}
        shown |= {_ticker(r.get("ticker") or "") for r in portfolio_excluded}
        unaccounted = sorted(t for t in outside if _ticker(t) not in shown)
        print(
            f"[telegram] holdings coverage: {len(held) - len(outside)} of "
            f"{len(held)} of his book is in the universe"
            + (f"; outside it: {', '.join(outside)}" if outside else "")
            + (f"; unaccounted (no row anywhere): {', '.join(unaccounted)}" if unaccounted
               else "; every held name has a row")
        )
    except Exception as exc:
        print(f"[telegram] holdings coverage unknown: {exc}")
    lines.append("")

    # ── 2. Waiting ────────────────────────────────────────────────────────────
    # His own holdings are never cut by the cap: every waiting holding is shown
    # with its reason. The rest is the top five by R2, then a count of the rest.
    eligible_set = {_ticker(d["ticker"]) for d in eligible}
    waiting = [r for t, r in rows.items() if t not in eligible_set]
    waiting.sort(key=lambda r: -(float(r.get("candidate_r2") or 0)))
    held_waiting = [r for r in waiting if _ticker(r["ticker"]) in held]
    other_waiting = [r for r in waiting if _ticker(r["ticker"]) not in held]
    shown_others = other_waiting[:BRIEF_WAIT_OTHERS_CAP]
    hidden = len(other_waiting) - len(shown_others)

    lines.append(f"*أسهم انتظار ({len(waiting)})*")
    if waiting:
        for r in held_waiting + shown_others:
            t = _ticker(r["ticker"])
            cp = float(r.get("current_price") or 0)
            lines.append(f"• {t} {cp:.2f} — {_held_mark(t, held)}{_wait_reason_ar(r)}")
        if hidden > 0:
            lines.append(f"و {hidden} كمان")
    else:
        lines.append("مفيش — كل الأسهم إما إشارة دخول أو مش في التغطية")
    lines.append("")

    # ── 3. Left the entry zone since the last saved snapshot ──────────────────
    left = _left_zone_lines(rows, prev, held)
    lines.append("*أسهم خرجت من منطقة الدخول*")
    if left:
        lines.extend(left)
    elif not prev:
        # No baseline yet: unknown, which is not the same as none.
        lines.append("مفيش — أول تشغيل، مفيش مقارنة لسه (يعني مش معروف، مش صفر)")
    else:
        lines.append("مفيش — مفيش سهم كان تحت الدخول وطلع فوقه")
    lines.append("")

    withheld = _withheld_lines(rows)
    if withheld:
        lines.append("*أسهم محجوبة*")
        lines.extend(withheld)
        lines.append("")

    brief_d = _iso_date(date_str)
    scan_day_ar = _ar_day_month(scan_d) if scan_d and brief_d and scan_d != brief_d else ""
    footer = f"البيانات: مسح {scan_day_ar + ' ' if scan_day_ar else ''}{scan_hm}"
    if session_ar:
        footer += f"، أسعار جلسة {session_ar}"
    lines.append(footer)
    if holdings_missing:
        lines.append("قائمة أسهمك مش متاحة — مفيش علامات النهاردة")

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
