"""
valuation.cost_of_capital — One cost of capital for every model of a company.

The models used to disagree with each other because they did not share inputs:
the intrinsic models discounted at a WACC built from a 1.0 beta and a 4%
terminal growth rate while the multiples models implied a 7-11% required
return, and nothing reconciled the two.  This module builds the single set of
rates the engine passes to every model for a ticker:

    ke      cost of equity, CAPM: risk-free + beta x equity risk premium
    wacc    cost of capital: ke for a bank or insurer (debt is operating
            inventory, not financing), ke/debt blend for everyone else
    g       nominal terminal growth consistent with inflation

Beta
----
The data providers return no beta for EGX names, so the previous code left the
seed value of 1.0 in place for all 27 companies.  A beta of 1.0 is not a
neutral assumption in a market where the index is dominated by banks and
telecoms: it overstates the cost of equity for the defensive names and
understates it for the cyclical ones.  Beta is estimated here from the price
history already in the repository (egypt_stocks_5yr_data_updated.csv), by
regressing weekly returns on an equal-weighted index of the names in that file.
The estimate, its window and its r-squared travel with the valuation, so a
reviewer can see whether a number rests on a regression or on a fallback.

Fallbacks, in order: the company's own regression (at least MIN_OBS weekly
observations and a positive r-squared), then the median beta of its valuation
group computed the same way, then 1.0 with the source recorded as such.

Terminal growth
---------------
A terminal growth rate must be consistent with the inflation the cash flows are
denominated in.  Egypt's cash flows are nominal Egyptian pounds; a 4% perpetual
growth rate against 13.9% headline inflation is a shrinking real business, and
it is what made every DCF value collapse.  Terminal growth here is the CBE's
long-run inflation target midpoint plus a real growth allowance, capped so that
it can never approach the discount rate.
"""
from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

# ── Assumption inputs, with the source each one rests on ──────────────────────

# CBE overnight deposit rate, effective 1 November 2026 (MPC 29 October 2026).
# Kept here only as the documented default: the live value comes from the
# assumptions row, which the scheduler refreshes.
DEFAULT_RISK_FREE = 0.2000

# Equity risk premium for Egypt: mature-market premium plus country risk.
DEFAULT_ERP = 0.0700

# Headline CPI, September 2026 (CBE MPC press release, 29 October 2026).
INFLATION_CURRENT = 0.139

# CBE inflation target, 7% +/- 2 percentage points, so the midpoint is 7%.
INFLATION_TARGET = 0.070

# Real growth a mature Egyptian business can hold forever.
REAL_TERMINAL_GROWTH = 0.020

# Terminal growth may never come within this margin of the discount rate, or the
# Gordon terminal value explodes and the model stops meaning anything.
MIN_SPREAD_OVER_GROWTH = 0.030

MIN_OBS = 60            # weekly observations required for a company beta
MAX_PANEL_AGE_DAYS = 30  # a panel older than this makes every beta a guess
MIN_R2 = 0.02           # below this the regression explains nothing
HISTORY_WINDOW_DAYS = 730   # two years of weekly returns

# Sectors whose debt is operating inventory rather than financing: discount
# their cash flows at the cost of equity, not a debt-weighted WACC.
EQUITY_ONLY_GROUPS = {"BANK", "FINANCIAL"}


@dataclass
class CostOfCapital:
    ticker: str
    risk_free: float
    erp: float
    beta: float
    beta_source: str
    ke: float
    wacc: float
    terminal_growth: float
    growth_basis: str
    inflation: float
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "ticker":          self.ticker,
            "risk_free_rate":  round(self.risk_free, 6),
            "equity_risk_premium": round(self.erp, 6),
            "beta":            round(self.beta, 4),
            "beta_source":     self.beta_source,
            "ke":              round(self.ke, 6),
            "wacc":            round(self.wacc, 6),
            "terminal_growth": round(self.terminal_growth, 6),
            "growth_basis":    self.growth_basis,
            "inflation":       self.inflation,
            "notes":           list(self.notes),
        }


# ── Price history ─────────────────────────────────────────────────────────────

_PANEL_CACHE: dict[str, dict[str, list[tuple[str, float]]]] = {}


def load_price_panel(path: str | Path) -> dict[str, list[tuple[str, float]]]:
    """Read the repository's wide OHLCV export into {symbol: [(date, close)]}.

    The file has two header rows: a date column and, for each symbol, five
    columns (Close, High, Low, Open, Volume).  Symbols carry the .CA suffix.
    """
    key = str(path)
    if key in _PANEL_CACHE:
        return _PANEL_CACHE[key]

    panel: dict[str, list[tuple[str, float]]] = {}
    p = Path(path)
    if not p.exists():
        _PANEL_CACHE[key] = panel
        return panel

    with p.open(newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        try:
            header = next(reader)          # Date, Close, High, ...
            symbols = next(reader)         # "", COMI.CA, COMI.CA, ...
        except StopIteration:
            _PANEL_CACHE[key] = panel
            return panel

        # Column index of each symbol's Close column
        close_cols: dict[str, int] = {}
        for i, sym in enumerate(symbols):
            if not sym or not sym.endswith(".CA"):
                continue
            if i < len(header) and header[i].strip().lower() == "close":
                close_cols.setdefault(sym, i)

        for row in reader:
            if not row:
                continue
            stamp = row[0].strip()
            if not stamp:
                continue
            for sym, col in close_cols.items():
                if col >= len(row):
                    continue
                raw = row[col].strip()
                if not raw:
                    continue
                try:
                    close = float(raw)
                except ValueError:
                    continue
                if close <= 0:
                    continue
                panel.setdefault(sym, []).append((stamp, close))

    _PANEL_CACHE[key] = panel
    return panel


def panel_last_date(panel: dict[str, list[tuple[str, float]]] | None) -> tuple[str | None, int | None]:
    """The newest date in the panel and how many days old it is.

    A beta is a relationship measured over a window. When the window stops six
    months ago the number is still arithmetically fine and no longer describes
    the market the valuation is priced against, so the age is reported rather
    than assumed.
    """
    if not panel:
        return None, None
    newest = None
    for series in panel.values():
        if not series:
            continue
        last = series[-1][0]
        if newest is None or last > newest:
            newest = last
    if newest is None:
        return None, None
    try:
        last_d = datetime.strptime(newest[:10], "%Y-%m-%d").date()
    except ValueError:
        return newest, None
    return newest, (date.today() - last_d).days


def _weekly_returns(series: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """Compress a daily close series to one observation per ISO week."""
    weekly: dict[str, float] = {}
    for stamp, close in series:
        try:
            d = datetime.fromisoformat(stamp.replace("Z", "")).date()
        except ValueError:
            try:
                d = datetime.strptime(stamp, "%Y-%m-%d").date()
            except ValueError:
                continue
        iso = date.isocalendar(d)
        weekly[f"{iso[0]}-{iso[1]:02d}"] = close
    keys = sorted(weekly)
    return [(k, weekly[k]) for k in keys]


def _returns(weekly: list[tuple[str, float]]) -> dict[str, float]:
    out: dict[str, float] = {}
    for i in range(1, len(weekly)):
        prev = weekly[i - 1][1]
        if prev <= 0:
            continue
        out[weekly[i][0]] = weekly[i][1] / prev - 1.0
    return out


def _market_returns(panel: dict[str, list[tuple[str, float]]]) -> dict[str, float]:
    """Equal-weighted index of every name in the panel."""
    per_week: dict[str, list[float]] = {}
    for series in panel.values():
        for week, r in _returns(_weekly_returns(series)).items():
            per_week.setdefault(week, []).append(r)
    return {week: sum(v) / len(v) for week, v in per_week.items() if v}


def estimate_beta(
    ticker: str,
    panel: dict[str, list[tuple[str, float]]],
    market: dict[str, float] | None = None,
) -> dict | None:
    """Regress the company's weekly returns on the equal-weighted market.

    Returns {beta, r2, n, window_start, window_end} or None when the history is
    too short or the fit explains nothing.
    """
    symbol = ticker if ticker.endswith(".CA") else f"{ticker}.CA"
    series = panel.get(symbol)
    if not series:
        return None

    weekly = _weekly_returns(series)
    if not weekly:
        return None

    # Restrict to the most recent window
    if HISTORY_WINDOW_DAYS:
        cutoff = None
        try:
            last = datetime.strptime(weekly[-1][0] + "-1", "%G-%V-%u").date()
            cutoff = last.toordinal() - HISTORY_WINDOW_DAYS
        except ValueError:
            cutoff = None
        if cutoff:
            trimmed = []
            for week, close in weekly:
                try:
                    d = datetime.strptime(week + "-1", "%G-%V-%u").date()
                except ValueError:
                    continue
                if d.toordinal() >= cutoff:
                    trimmed.append((week, close))
            weekly = trimmed or weekly

    company = _returns(weekly)
    market = market if market is not None else _market_returns(panel)

    pairs = [(company[w], market[w]) for w in sorted(company) if w in market]
    n = len(pairs)
    if n < MIN_OBS:
        return None

    mean_x = sum(p[1] for p in pairs) / n
    mean_y = sum(p[0] for p in pairs) / n
    sxx = sum((p[1] - mean_x) ** 2 for p in pairs)
    if sxx <= 0:
        return None
    sxy = sum((p[1] - mean_x) * (p[0] - mean_y) for p in pairs)
    beta = sxy / sxx

    syy = sum((p[0] - mean_y) ** 2 for p in pairs)
    r2 = (sxy * sxy) / (sxx * syy) if syy > 0 else 0.0
    if r2 < MIN_R2:
        return None
    if not math.isfinite(beta):
        return None

    return {
        "beta":         round(beta, 4),
        "r2":           round(r2, 4),
        "n":            n,
        "window_start": weekly[0][0],
        "window_end":   weekly[-1][0],
    }


def group_beta_median(
    tickers: list[str],
    panel: dict[str, list[tuple[str, float]]],
) -> float | None:
    """Median estimated beta across a valuation group's members."""
    market = _market_returns(panel)
    betas = []
    for t in tickers:
        est = estimate_beta(t, panel, market)
        if est:
            betas.append(est["beta"])
    if not betas:
        return None
    betas.sort()
    mid = len(betas) // 2
    return betas[mid] if len(betas) % 2 else (betas[mid - 1] + betas[mid]) / 2


# ── The cost of capital itself ────────────────────────────────────────────────

def terminal_growth(ke: float, inflation: float = INFLATION_TARGET) -> tuple[float, str]:
    """Nominal terminal growth consistent with the inflation in the cash flows."""
    g = inflation + REAL_TERMINAL_GROWTH
    basis = (
        f"inflation target {inflation:.1%} + real growth {REAL_TERMINAL_GROWTH:.1%}"
    )
    ceiling = ke - MIN_SPREAD_OVER_GROWTH
    if g > ceiling:
        g = max(ceiling, 0.0)
        basis += f", capped at {g:.1%} to stay {MIN_SPREAD_OVER_GROWTH:.1%} below Ke"
    return g, basis


def build_cost_of_capital(
    ticker: str,
    assumptions: dict,
    valuation_group: str,
    financials: list[dict] | None = None,
    panel: dict[str, list[tuple[str, float]]] | None = None,
    group_members: list[str] | None = None,
) -> CostOfCapital:
    """Build the one set of rates every model for this ticker will use."""
    notes: list[str] = []

    risk_free = float(assumptions.get("risk_free_rate") or DEFAULT_RISK_FREE)
    erp = float(assumptions.get("equity_risk_premium") or DEFAULT_ERP)
    if risk_free < 0 or erp <= 0:
        notes.append("assumption outside a usable range; default applied")
        risk_free = DEFAULT_RISK_FREE if risk_free < 0 else risk_free
        erp = DEFAULT_ERP if erp <= 0 else erp

    # A stale panel silently weakens every beta, so its age is stated.
    _panel_last, _panel_age = panel_last_date(panel)
    if _panel_age is not None and _panel_age > MAX_PANEL_AGE_DAYS:
        notes.append(
            f"price panel ends {_panel_last} ({_panel_age} days old): betas are "
            f"estimated on stale data"
        )

    # Beta: company regression, then group median, then 1.0
    beta, beta_source = 1.0, "default 1.0 (no usable price history)"
    if panel:
        est = estimate_beta(ticker, panel)
        if est:
            beta = est["beta"]
            beta_source = (
                f"weekly regression vs equal-weighted EGX panel, "
                f"{est['window_start']}..{est['window_end']}, "
                f"n={est['n']}, r2={est['r2']}"
            )
        elif group_members:
            gm = group_beta_median(group_members, panel)
            if gm is not None:
                beta = gm
                beta_source = f"median of {valuation_group} group estimates"

    if beta_source.startswith("default 1.0") and _panel_last and (
        _panel_age is not None and _panel_age > MAX_PANEL_AGE_DAYS
    ):
        # Say why there is no beta: the panel is stale, not the company.
        beta_source = (
            f"default 1.0 (price panel ends {_panel_last}, {_panel_age} days old)"
        )

    # A beta is a slope, not a promise: keep it inside a range a reviewer can
    # defend rather than let a thin regression imply a 0.05 or a 2.5.
    if beta < 0.20:
        notes.append(f"beta {beta:.2f} floored at 0.20")
        beta = 0.20
    elif beta > 1.80:
        notes.append(f"beta {beta:.2f} capped at 1.80")
        beta = 1.80

    ke = risk_free + beta * erp
    g, g_basis = terminal_growth(ke)

    if valuation_group in EQUITY_ONLY_GROUPS:
        wacc = ke
        notes.append("bank/insurer: discounted at cost of equity, not a debt-weighted WACC")
    else:
        wacc = ke
        # A debt-weighted WACC is only meaningful with a market value of debt and
        # a cost of debt.  The statement carries book debt but no interest
        # expense consistently, so the engine discounts at ke rather than
        # inventing a debt weight; recorded here so the choice is visible.
        notes.append("no reliable market cost of debt; discounted at cost of equity")

    return CostOfCapital(
        ticker=ticker,
        risk_free=risk_free,
        erp=erp,
        beta=beta,
        beta_source=beta_source,
        ke=ke,
        wacc=wacc,
        terminal_growth=g,
        growth_basis=g_basis,
        inflation=INFLATION_CURRENT,
        notes=notes,
    )
