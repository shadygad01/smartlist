"""
valuation.normalization_engine — Source-specific schema normalization for IVE V2.

Maps raw provider data to the canonical IVE schema before validation and storage.
Each data source has a dedicated normalizer class.
Extensible: add new source normalizers by subclassing BaseNormalizer.
Never called during scanner execution.
"""
from __future__ import annotations

from typing import Any

# Canonical field → statement type mapping (used by data_sources table)
FIELD_STATEMENT: dict[str, str] = {
    "revenue":             "income",
    "gross_profit":        "income",
    "operating_income":    "income",
    "ebit":                "income",
    "net_income":          "income",
    "eps":                 "income",
    "dividend":            "income",
    "cash":                "balance",
    "debt":                "balance",
    "equity":              "balance",
    "assets":              "balance",
    "liabilities":         "balance",
    "book_value":          "balance",
    "shares":              "balance",
    "operating_cash_flow": "cashflow",
    "free_cash_flow":      "cashflow",
    "capex":               "cashflow",
    "ebitda":              "derived",
    "roe":                 "derived",
    "roic":                "derived",
}


def _safe_float(val: Any) -> float | None:
    try:
        v = float(val)
        return None if (v != v) else v  # NaN guard
    except (TypeError, ValueError):
        return None


class YFinanceNormalizer:
    """
    Normalizes raw yfinance DataFrames and info dicts into canonical IVE schema.

    yfinance returns:
      .financials   → income statement DataFrame (columns=period timestamps, index=field names)
      .balance_sheet → balance sheet DataFrame
      .cashflow      → cash flow statement DataFrame
      .info          → dict of market/company metadata
    """

    # Income statement: canonical_field → [yfinance row labels in priority order]
    _INC: dict[str, list[str]] = {
        # The provider labels EGX revenue "Operating Revenue" (PHAR 7.591bn,
        # MIPH 6.438bn, NIPH 1.290bn, MCRO 0.730bn FY2025), so a revenue row
        # that only looked for "Total Revenue" stored None for four of the five
        # pharma names and the gap was read as a missing source line.
        "revenue":          ["Total Revenue", "Operating Revenue", "Revenue"],
        "gross_profit":     ["Gross Profit"],
        "operating_income": ["Operating Income", "Operating Profit", "EBIT"],
        "ebit":             ["EBIT", "Operating Income"],
        "net_income":       ["Net Income", "Net Income Common Stockholders"],
        "eps":              ["Basic EPS", "Diluted EPS", "EPS Basic"],
    }

    # Cash flow rows used to derive per-share annual dividend
    _DIV_CF: list[str] = [
        "Cash Dividends Paid",
        "Common Stock Dividends Paid",
        "Payment Of Dividends",
    ]

    # Balance sheet
    _BAL: dict[str, list[str]] = {
        "cash":        ["Cash And Cash Equivalents",
                        "Cash Cash Equivalents And Short Term Investments"],
        "debt":        ["Total Debt", "Long Term Debt And Capital Lease Obligation"],
        "equity":      ["Stockholders Equity", "Total Equity Gross Minority Interest",
                        "Common Stock Equity"],
        "assets":      ["Total Assets"],
        "liabilities": ["Total Liabilities Net Minority Interest", "Total Liabilities"],
        "book_value":  ["Book Value", "Common Stock Equity", "Stockholders Equity"],
        "shares":      ["Ordinary Shares Number", "Share Issued"],
    }

    # Cash flow
    _CF: dict[str, list[str]] = {
        "operating_cash_flow": ["Operating Cash Flow", "Cash Flow From Operations",
                                "Total Cash From Operating Activities"],
        "capex":               ["Capital Expenditure", "Capital Expenditures"],
    }

    # D&A rows used to compute EBITDA
    _DA: list[str] = [
        "Depreciation And Amortization",
        "Depreciation Amortization Depletion",
    ]

    def normalize_financials(
        self,
        inc_df: Any,   # pd.DataFrame or None
        bal_df: Any,   # pd.DataFrame or None
        cf_df:  Any,   # pd.DataFrame or None
    ) -> list[dict]:
        """
        Build canonical annual financial rows from yfinance DataFrames.
        Returns list sorted by year ascending.
        """
        if inc_df is None or getattr(inc_df, "empty", True):
            return []

        rows: list[dict] = []
        for col in inc_df.columns:
            try:
                yr = col.year if hasattr(col, "year") else int(str(col)[:4])
            except Exception:
                continue

            def _g(df: Any, *keys: str) -> float | None:
                for k in keys:
                    try:
                        if df is not None and k in df.index:
                            return _safe_float(df.loc[k, col])
                    except Exception:
                        pass
                return None

            # Income statement
            revenue    = _g(inc_df, *self._INC["revenue"])
            gross_p    = _g(inc_df, *self._INC["gross_profit"])
            op_income  = _g(inc_df, *self._INC["operating_income"])
            ebit       = _g(inc_df, *self._INC["ebit"])
            net_income = _g(inc_df, *self._INC["net_income"])
            eps        = _g(inc_df, *self._INC["eps"])

            # Balance sheet
            cash     = _g(bal_df, *self._BAL["cash"])
            debt     = _g(bal_df, *self._BAL["debt"])
            equity   = _g(bal_df, *self._BAL["equity"])
            assets   = _g(bal_df, *self._BAL["assets"])
            liab     = _g(bal_df, *self._BAL["liabilities"])
            book_val = _g(bal_df, *self._BAL["book_value"])
            shares   = _g(bal_df, *self._BAL["shares"])

            # Per-share annual dividend: total from CF ÷ shares (never income stmt total)
            _total_div = _g(cf_df, *self._DIV_CF)
            dividend: float | None = None
            if _total_div is not None and shares and shares > 0:
                dividend = round(abs(_total_div) / shares, 4)

            # Cash flow
            op_cf = _g(cf_df, *self._CF["operating_cash_flow"])
            capex = _g(cf_df, *self._CF["capex"])

            # Derived: FCF = operating CF + capex (capex is negative in yfinance)
            # FCF is NULL when capex is missing — never estimate from operating CF alone.
            fcf = None
            if op_cf is not None and capex is not None:
                fcf = op_cf + capex

            # Derived: EBITDA
            ebitda = None
            if op_income is not None:
                da = _g(cf_df, *self._DA)
                if da is not None:
                    ebitda = op_income + abs(da)

            # Derived: ROE
            roe = None
            if net_income is not None and equity and equity != 0:
                roe = round(net_income / equity, 4)

            # Derived: ROIC (uses 22.5% EGX tax rate as fallback)
            roic = None
            if ebit is not None and debt is not None and equity and (debt + equity) != 0:
                roic = round(ebit * (1 - 0.225) / (debt + equity), 4)

            rows.append({
                "year":                 yr,
                "quarter":              None,   # annual-only for yfinance
                "revenue":              revenue,
                "gross_profit":         gross_p,
                "operating_income":     op_income,
                "ebit":                 ebit,
                "ebitda":               ebitda,
                "net_income":           net_income,
                "operating_cash_flow":  op_cf,
                "free_cash_flow":       fcf,
                "cash":                 cash,
                "debt":                 debt,
                "equity":               equity,
                "assets":               assets,
                "liabilities":          liab,
                "book_value":           book_val,
                "eps":                  eps,
                "dividend":             dividend,
                "roe":                  roe,
                "roic":                 roic,
                "capex":                capex,
                "shares":               shares,
            })

        return sorted(rows, key=lambda r: r["year"])

    def normalize_ttm(
        self,
        annual_rows: list[dict],
        annual_inc_df: Any,
        quarterly_inc_df: Any,
        quarterly_bal_df: Any,
        quarterly_cf_df: Any,
    ) -> dict | None:
        """Build a TTM row from the latest annual plus comparable quarters.

        Formula for flow fields: annual + latest quarter - same quarter last
        year.  This avoids summing yfinance columns that may contain cumulative
        transitional-period values.  Returns None when the comparable period is
        unavailable or no quarter is newer than the annual statement.
        """
        if not annual_rows or annual_inc_df is None or quarterly_inc_df is None:
            return None
        if getattr(annual_inc_df, "empty", True) or getattr(quarterly_inc_df, "empty", True):
            return None

        annual_cols = sorted(annual_inc_df.columns)
        quarter_cols = sorted(quarterly_inc_df.columns)
        if not annual_cols or not quarter_cols:
            return None
        annual_date = annual_cols[-1]
        current_col = quarter_cols[-1]
        if current_col <= annual_date:
            return None

        comparable_col = next(
            (
                col for col in reversed(quarter_cols[:-1])
                if getattr(col, "month", None) == getattr(current_col, "month", None)
                and abs((current_col - col).days - 365) <= 7
            ),
            None,
        )
        if comparable_col is None:
            return None

        base = dict(max(annual_rows, key=lambda row: row["year"]))

        def _g(df: Any, col: Any, keys: list[str]) -> float | None:
            for key in keys:
                try:
                    if df is not None and key in df.index and col in df.columns:
                        return _safe_float(df.loc[key, col])
                except Exception:
                    pass
            return None

        row = dict(base)
        row["year"] = int(current_col.year)
        row["quarter"] = f"TTM {current_col.date().isoformat()}"

        for field, keys in self._INC.items():
            current = _g(quarterly_inc_df, current_col, keys)
            comparable = _g(quarterly_inc_df, comparable_col, keys)
            annual = base.get(field)
            row[field] = (
                round(annual + current - comparable, 4)
                if annual is not None and current is not None and comparable is not None
                else None
            )

        for field, keys in self._CF.items():
            current = _g(quarterly_cf_df, current_col, keys)
            comparable = _g(quarterly_cf_df, comparable_col, keys)
            annual = base.get(field)
            row[field] = (
                round(annual + current - comparable, 4)
                if annual is not None and current is not None and comparable is not None
                else None
            )

        # Latest balance-sheet snapshot, never summed.
        for field, keys in self._BAL.items():
            current = _g(quarterly_bal_df, current_col, keys)
            if current is not None:
                row[field] = current

        op_cf, capex = row.get("operating_cash_flow"), row.get("capex")
        row["free_cash_flow"] = (
            round(op_cf + capex, 4)
            if op_cf is not None and capex is not None
            else None
        )

        # EBITDA is rolled only when all three comparable components exist.
        da_current = _g(quarterly_cf_df, current_col, self._DA)
        da_comparable = _g(quarterly_cf_df, comparable_col, self._DA)
        if base.get("ebitda") is not None and da_current is not None and da_comparable is not None:
            row["ebitda"] = round(
                base["ebitda"] + abs(da_current) - abs(da_comparable), 4
            )
        else:
            row["ebitda"] = None

        shares = row.get("shares")
        if row.get("eps") is None and row.get("net_income") is not None and shares and shares > 0:
            row["eps"] = round(row["net_income"] / shares, 4)
        equity = row.get("equity")
        row["roe"] = (
            round(row["net_income"] / equity, 4)
            if row.get("net_income") is not None and equity
            else None
        )
        row["roic"] = None
        return row

    def normalize_market_data(self, info: dict) -> dict:
        """Map yfinance info dict to canonical market/company schema."""
        return {
            "company_name":        info.get("longName") or info.get("shortName") or "",
            "sector":              info.get("sector", ""),
            "industry":            info.get("industry", ""),
            "currency":            info.get("currency", "EGP"),
            # Statements are filed in the reporting currency, which can differ
            # from the currency the shares trade in (ORAS files in USD, trades
            # in EGP). Captured here so the scheduler can convert before the
            # models see the numbers.
            "financial_currency":  info.get("financialCurrency") or info.get("currency", "EGP"),
            "shares_outstanding":  _safe_float(info.get("sharesOutstanding")),
            "current_price":       _safe_float(
                info.get("currentPrice") or info.get("regularMarketPrice")
            ),
            "market_cap":          _safe_float(info.get("marketCap")),
            "beta":                _safe_float(info.get("beta")),
            "trailing_pe":         _safe_float(info.get("trailingPE")),
            "forward_pe":          _safe_float(info.get("forwardPE")),
            "pb_ratio":            _safe_float(info.get("priceToBook")),
            "enterprise_value":    _safe_float(info.get("enterpriseValue")),
            "ev_ebitda":           _safe_float(info.get("enterpriseToEbitda")),
            "dividend_yield":      _safe_float(info.get("dividendYield")),
            # Per-share annual dividend from info (fallback if CF statement missing)
            "dividend_rate":       _safe_float(
                info.get("dividendRate") or info.get("trailingAnnualDividendRate")
            ),
            "analyst_target":      _safe_float(info.get("targetMeanPrice")),
            "analyst_low":         _safe_float(info.get("targetLowPrice")),
            "analyst_high":        _safe_float(info.get("targetHighPrice")),
            "analyst_recs":        info.get("recommendationKey", ""),
            "analyst_count":       info.get("numberOfAnalystOpinions"),
        }

    def normalize_analyst_consensus(self, market_data: dict, date_iso: str) -> list[dict]:
        """Build canonical analyst consensus rows from normalized market data."""
        records: list[dict] = []

        if market_data.get("analyst_target"):
            records.append({
                "source":         "yfinance_mean",
                "target_price":   market_data["analyst_target"],
                "recommendation": market_data.get("analyst_recs", ""),
                "date":           date_iso,
            })

        if market_data.get("analyst_low"):
            records.append({
                "source":         "yfinance_low",
                "target_price":   market_data["analyst_low"],
                "recommendation": market_data.get("analyst_recs", ""),
                "date":           date_iso,
            })

        if market_data.get("analyst_high"):
            records.append({
                "source":         "yfinance_high",
                "target_price":   market_data["analyst_high"],
                "recommendation": market_data.get("analyst_recs", ""),
                "date":           date_iso,
            })

        return records


def get_normalizer(source_name: str) -> YFinanceNormalizer:
    """
    Return the appropriate normalizer for a given source name.
    Future: add AlphaVantageNormalizer, PolygonNormalizer, etc.
    """
    return YFinanceNormalizer()
