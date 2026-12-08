"""
Constitutional Gate — Single Source of Truth for constitutional BUY eligibility.

ONE function. ONE decision. Zero tolerance for duplicate gate logic.

Architecture contract:
  - is_constitutional_buy() is the ONLY place where BUY eligibility is evaluated.
  - All presentation layers (Dashboard, Morning Email, Alert Email, Telegram,
    Timeline, Universe Snapshot) MUST import and call this function.
  - No layer may define its own thresholds, tolerances, or price buffers.
  - No layer may re-evaluate eligibility from raw R2/score/price values.

Violations of this contract cause Dashboard ≠ Email ≠ Telegram inconsistency.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import date as _date, datetime, timedelta, timezone

# ── Constitutional thresholds ─────────────────────────────────────────────────
# DO NOT COPY THESE VALUES INTO OTHER FILES.
# Import from here: from constitutional_gate import CONST_R2_MIN, CONST_SCORE_MIN

CONST_R2_MIN    = 60.0   # minimum discount-quality R2 score
CONST_SCORE_MIN = 35.0   # minimum expected reward score

# ── Price gate ────────────────────────────────────────────────────────────────
# Strict: no tolerance buffer.
# Alert path and display path must use the SAME gate.
# History: a 2% buffer (entry * 1.02) was previously used in detect_signal_changes()
# but NOT in dashboard._s_buy_signals(). This caused email to show signals the
# dashboard did not show — a Constitutional Single Source of Truth violation.
# Fixed: strict gate everywhere.
PRICE_TOLERANCE = 0.0


# ── Entry reference expiry ────────────────────────────────────────────────────
# constitutional_entry_price is the price on the day the event registered: a
# fixed historical anchor, not a live zone. With no expiry a stock that halves
# stays "at or below entry" forever, so the daily entry list fills up with
# setups that are long dead (ORHD: registered 2026-10-11 and still 55% below its
# reference weeks later). A reference is live only while BOTH hold:
#
#   1. it registered within CONST_ENTRY_MAX_AGE_SESSIONS EGX sessions, and
#   2. price is no more than CONST_ENTRY_MAX_DISTANCE_BELOW_PCT below it
#      (a deeper fall means the level was broken, not that a discount is open).
#
# Failing either marks the reference expired: the ticker stops counting as a
# fresh entry. It is reclassified, never silently dropped — the age and the
# distance stay attached to the decision so any display can show why.
CONST_ENTRY_MAX_AGE_SESSIONS       = 30     # ~6 EGX weeks (Sun-Thu sessions)
CONST_ENTRY_MAX_DISTANCE_BELOW_PCT = 25.0


# ── Entry reference age ───────────────────────────────────────────────────────

def _as_date(value) -> _date:
    """Accept date, datetime or ISO string; return a date."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, _date):
        return value
    return _date.fromisoformat(str(value)[:10])


def egx_sessions_between(start, end) -> int:
    """
    Count EGX trading sessions in (start, end].

    Calendar-only: Friday and Saturday are skipped, public holidays are not
    known here (time_authority owns the trading week). Same day returns 0.
    """
    from time_authority import is_trading_day

    s, e = _as_date(start), _as_date(end)
    if e <= s:
        return 0
    sessions = 0
    day = s
    while day < e:
        day += timedelta(days=1)
        if is_trading_day(day):
            sessions += 1
    return sessions


@dataclass(frozen=True)
class EntryReferenceState:
    """Whether a constitutional entry reference still describes a live setup."""
    live:         bool
    age_sessions: int | None
    distance_pct: float | None
    reason:       str


def entry_reference_state(
    entry_date,
    entry_price: float,
    current_price: float,
    as_of=None,
) -> EntryReferenceState:
    """
    Evaluate the expiry rule for one entry reference.

    entry_date  : ISO date the event registered ('' or None → age unknown, only
                  the distance rule applies)
    entry_price : the reference price (<= 0 → no reference established)
    current_price: today's price
    as_of       : date to measure age against (defaults to today in Cairo)
    """
    if entry_price is None or entry_price <= 0:
        return EntryReferenceState(True, None, None, "no entry reference established")

    distance = None
    if current_price and current_price > 0:
        distance = round((current_price - entry_price) / entry_price * 100, 2)

    age = None
    if entry_date:
        try:
            if as_of is None:
                from time_authority import today_cairo
                as_of = today_cairo()
            age = egx_sessions_between(entry_date, as_of)
        except Exception:
            age = None

    problems: list[str] = []
    if age is not None and age > CONST_ENTRY_MAX_AGE_SESSIONS:
        problems.append(
            f"registered {age} sessions ago (max {CONST_ENTRY_MAX_AGE_SESSIONS})"
        )
    if distance is not None and distance < -CONST_ENTRY_MAX_DISTANCE_BELOW_PCT:
        problems.append(
            f"price {abs(distance):.1f}% below reference "
            f"(max {CONST_ENTRY_MAX_DISTANCE_BELOW_PCT:.0f}%)"
        )

    if problems:
        return EntryReferenceState(
            False, age, distance, "Entry reference expired — " + "; ".join(problems)
        )
    if age is None:
        return EntryReferenceState(True, None, distance, "Entry reference live (age unknown)")
    return EntryReferenceState(True, age, distance, f"Entry reference live ({age} sessions old)")


# ── Decision object ───────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ConstitutionalDecision:
    """
    Immutable result of one constitutional eligibility evaluation for one ticker.

    Produced by evaluate(). Consumed by presentation layers.
    No consumer may re-evaluate eligibility; they must render this object as-is.
    """
    ticker:                    str
    event_type:                str    # FIRST_BUY | RE_ACCUMULATION | NONE
    eligible:                  bool
    constitutional_entry_price: float
    current_price:             float
    constitutional_r2:         float
    constitutional_score:      float
    reason:                    str    # human-readable gate outcome
    sector:                    str
    event_date:                str
    return_pct:                float
    status:                    str
    generated_at:              str
    # Entry reference freshness (see entry_reference_state)
    entry_age_sessions:        int | None = None
    entry_reference_live:      bool = True
    entry_reference_reason:    str = ""

    def as_dict(self) -> dict:
        """Return plain dict for downstream consumers that expect dict (e.g. register_alert_events)."""
        return asdict(self)


# ── Single gate function ──────────────────────────────────────────────────────

def is_constitutional_buy(
    r2: float,
    score: float,
    current_price: float,
    entry_price: float,
    *,
    entry_date: str | None = None,
    as_of=None,
) -> bool:
    """
    Single constitutional BUY gate.

    Returns True when ALL conditions are simultaneously met:
      1. R2 >= CONST_R2_MIN (60) — discount quality threshold
      2. score >= CONST_SCORE_MIN (35) — expected reward threshold
      3. current_price <= entry_price — price at or below entry zone
         (entry_price <= 0 means the price gate passes — entry not yet established)
      4. the entry reference is still live — not older than
         CONST_ENTRY_MAX_AGE_SESSIONS and not more than
         CONST_ENTRY_MAX_DISTANCE_BELOW_PCT below it (see entry_reference_state)

    entry_date is the date the reference registered. Pass it wherever it is
    known: without it the age half of rule 4 cannot be evaluated and a stale
    setup keeps counting as a fresh entry.

    This is the ONLY authoritative eligibility function.
    Do not inline these conditions elsewhere.
    """
    if r2 < CONST_R2_MIN or score < CONST_SCORE_MIN:
        return False
    if entry_price <= 0:
        return True
    if current_price > entry_price:
        return False
    if entry_date:
        if not entry_reference_state(entry_date, entry_price, current_price, as_of).live:
            return False
    return True


def evaluate(
    ticker: str,
    r2: float,
    score: float,
    current_price: float,
    entry_price: float,
    *,
    event_type: str = "FIRST_BUY",
    sector: str = "",
    event_date: str = "",
    entry_date: str = "",
    as_of=None,
    return_pct: float = 0.0,
    status: str = "",
    generated_at: str = "",
) -> ConstitutionalDecision:
    """
    Evaluate constitutional BUY eligibility and return an immutable ConstitutionalDecision.

    Called by detect_signal_changes() (alert pipeline) and dashboard._s_buy_signals()
    (display pipeline). All callers receive the same decision object — no divergence possible.
    """
    if not generated_at:
        generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # The reference date is the event date unless an explicit one is given.
    ref_date = entry_date or event_date
    # Age is measured against the snapshot's own date when one is supplied, so a
    # replay of a stored decision reproduces the original verdict exactly.
    ref_as_of = as_of or (str(generated_at)[:10] if generated_at else None)
    reference = entry_reference_state(ref_date, entry_price, current_price, ref_as_of)

    eligible = is_constitutional_buy(
        r2, score, current_price, entry_price,
        entry_date=ref_date or None, as_of=ref_as_of,
    )

    if not eligible:
        if r2 < CONST_R2_MIN:
            reason = f"R2={r2:.1f} < {CONST_R2_MIN} (threshold not met)"
        elif score < CONST_SCORE_MIN:
            reason = f"Score={score:.1f} < {CONST_SCORE_MIN} (threshold not met)"
        elif entry_price > 0 and current_price > entry_price:
            pct_above = round((current_price - entry_price) / entry_price * 100, 2) if entry_price > 0 else 0.0
            reason = f"Price={current_price:.4f} > Entry={entry_price:.4f} (+{pct_above:.2f}% above)"
        else:
            reason = reference.reason
    else:
        dist = round((current_price - entry_price) / entry_price * 100, 2) if entry_price > 0 else 0.0
        reason = (
            f"R2={r2:.1f} Score={score:.1f} "
            f"Price={current_price:.4f} Entry={entry_price:.4f} ({dist:+.2f}%)"
        )

    return ConstitutionalDecision(
        ticker=ticker,
        event_type=event_type,
        eligible=eligible,
        constitutional_entry_price=entry_price if entry_price > 0 else current_price,
        current_price=current_price,
        constitutional_r2=r2,
        constitutional_score=score,
        reason=reason,
        sector=sector,
        event_date=event_date,
        return_pct=return_pct,
        status=status,
        generated_at=generated_at,
        entry_age_sessions=reference.age_sessions,
        entry_reference_live=reference.live,
        entry_reference_reason=reference.reason,
    )
