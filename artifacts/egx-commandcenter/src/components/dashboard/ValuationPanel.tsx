import React, { useState } from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';
import type { ValuationCard } from '@/types/snapshot';

function _pct(a: number, b: number): string {
  if (!b) return '—';
  const v = ((a - b) / b) * 100;
  return `${v >= 0 ? '+' : ''}${v.toFixed(1)}%`;
}

function _mos(fair: number, price: number): string {
  if (!fair || fair <= 0) return '—';
  const v = ((fair - price) / fair) * 100;
  return `${v >= 0 ? '+' : ''}${v.toFixed(1)}%`;
}

export default function ValuationPanel({
  valuation,
  currentPrice,
  defaultExpanded = false,
}: {
  valuation: ValuationCard;
  currentPrice: number;
  defaultExpanded?: boolean;
}) {
  const [collapsed, setCollapsed] = useState(!defaultExpanded);

  if (valuation.withheld) {
    // The engine declined to value this name. Say so where the numbers would
    // have been: a holding that silently loses its valuation is worse than a
    // stated gap.
    return (
      <div
        style={{ borderTop: '1px solid rgba(255,255,255,0.06)', backgroundColor: 'rgba(255,255,255,0.02)' }}
        title={valuation.withheld_reason || undefined}
      >
        <div className="w-full flex items-center justify-between gap-2 px-5 py-2.5">
          <div className="flex items-center gap-2">
            <span className="font-mono" style={{ fontSize: '9px', color: '#8b8fa8', letterSpacing: '0.07em' }}>INSTITUTIONAL VALUATION</span>
            <span
              className="font-mono px-2 py-0.5 rounded"
              style={{ fontSize: '9px', color: '#eab308', backgroundColor: 'rgba(234,179,8,0.1)', border: '1px solid rgba(234,179,8,0.3)' }}
            >
              محجوب
            </span>
          </div>
        </div>
        <p
          dir="rtl"
          className="px-5 pb-2.5"
          style={{ fontSize: '11px', color: '#8b8fa8', lineHeight: 1.6 }}
        >
          {valuation.withheld_reason_ar || 'لا تُنشَر قيمة عادلة لهذا السهم.'}
        </p>
      </div>
    );
  }

  const fv = valuation.weighted_fair_value;
  if (fv == null) return null;

  // The range the models produced; older snapshots only carry the bull/base/bear
  // aliases, which hold the same high/fair/low numbers.
  const rangeHigh  = valuation.range_high ?? valuation.bull_case ?? null;
  const rangeLow   = valuation.range_low ?? valuation.bear_case ?? null;

  const upside     = _pct(fv, currentPrice);
  const mos        = _mos(fv, currentPrice);
  const upsideNum  = currentPrice ? ((fv - currentPrice) / currentPrice) * 100 : 0;
  const upsideColor = upsideNum >= 0 ? '#10b981' : '#ef4444';

  return (
    <div style={{ borderTop: '1px solid rgba(255,255,255,0.06)', backgroundColor: 'rgba(80,216,208,0.03)' }}>
      <button
        onClick={() => setCollapsed(!collapsed)}
        className="w-full flex items-center justify-between px-5 py-2.5"
        style={{ background: 'none', cursor: 'pointer' }}
      >
        <div className="flex items-center gap-2">
          <span className="font-mono" style={{ fontSize: '9px', color: '#8b8fa8', letterSpacing: '0.07em' }}>INSTITUTIONAL VALUATION</span>
          <span
            className="font-mono px-2 py-0.5 rounded"
            style={{ fontSize: '9px', color: '#50d8d0', backgroundColor: 'rgba(80,216,208,0.1)', border: '1px solid rgba(80,216,208,0.3)' }}
          >
            FV {fv.toFixed(2)}
          </span>
          <span className="font-mono font-bold" style={{ fontSize: '9px', color: upsideColor }}>
            {upside}
          </span>
          <span className="font-mono" style={{ fontSize: '8px', color: '#8b8fa8' }}>
            valued {valuation.valuation_date}
          </span>
        </div>
        {collapsed
          ? <ChevronDown size={11} style={{ color: '#8b8fa8' }} />
          : <ChevronUp size={11} style={{ color: '#8b8fa8' }} />}
      </button>

      {!collapsed && (
        <div className="px-5 pb-3 flex flex-col gap-2">
          <div className="flex items-center gap-2 mb-0.5">
            <span
              className="font-mono px-2 py-0.5 rounded"
              style={{ fontSize: '9px', color: '#50d8d0', backgroundColor: 'rgba(80,216,208,0.1)', border: '1px solid rgba(80,216,208,0.3)' }}
            >
              {valuation.valuation_date}
            </span>
            {(valuation.last_stmt_quarter || valuation.last_stmt_year) && (
              <span className="font-mono" style={{ fontSize: '9px', color: '#8b8fa8' }}>
                {valuation.last_stmt_quarter ?? `FY${valuation.last_stmt_year}`}
              </span>
            )}
          </div>

          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <div>
              <p className="font-mono" style={{ fontSize: '8px', color: '#8b8fa8', letterSpacing: '0.07em', marginBottom: '2px' }}>FAIR VALUE</p>
              <p className="font-mono font-bold tabular-nums" style={{ fontSize: '14px', color: '#50d8d0' }}>
                {fv.toFixed(2)}
              </p>
              <p className="font-mono" style={{ fontSize: '8px', color: '#8b8fa8' }}>weighted</p>
            </div>
            <div>
              <p className="font-mono" style={{ fontSize: '8px', color: '#8b8fa8', letterSpacing: '0.07em', marginBottom: '2px' }}>UPSIDE</p>
              <p className="font-mono font-bold tabular-nums" style={{ fontSize: '14px', color: upsideColor }}>
                {upside}
              </p>
              <p className="font-mono" style={{ fontSize: '8px', color: '#8b8fa8' }}>vs current price</p>
            </div>
            <div>
              <p className="font-mono" style={{ fontSize: '8px', color: '#8b8fa8', letterSpacing: '0.07em', marginBottom: '2px' }}>MARGIN OF SAFETY</p>
              <p className="font-mono font-bold tabular-nums" style={{ fontSize: '14px', color: upsideColor }}>
                {mos}
              </p>
              <p className="font-mono" style={{ fontSize: '8px', color: '#8b8fa8' }}>vs fair value</p>
            </div>
            <div>
              <p className="font-mono" style={{ fontSize: '8px', color: '#8b8fa8', letterSpacing: '0.07em', marginBottom: '2px' }}>MODEL RANGE</p>
              <p className="font-mono tabular-nums" style={{ fontSize: '10px', color: '#10b981' }}>
                ▲ {rangeHigh != null ? rangeHigh.toFixed(2) : '—'}
              </p>
              <p className="font-mono tabular-nums" style={{ fontSize: '10px', color: '#f0b840' }}>
                ◆ {fv.toFixed(2)}
              </p>
              <p className="font-mono tabular-nums" style={{ fontSize: '10px', color: '#ef4444' }}>
                ▼ {rangeLow != null ? rangeLow.toFixed(2) : '—'}
              </p>
            </div>
          </div>

          {valuation.analyst_consensus_price != null && (
            <div className="flex items-center gap-2 mt-1">
              <span className="font-mono" style={{ fontSize: '8px', color: '#8b8fa8', letterSpacing: '0.07em' }}>ANALYST CONSENSUS</span>
              <span className="font-mono font-bold tabular-nums" style={{ fontSize: '11px', color: '#a78bfa' }}>
                {valuation.analyst_consensus_price.toFixed(2)}
              </span>
              <span className="font-mono" style={{ fontSize: '9px', color: upsideColor }}>
                {_pct(valuation.analyst_consensus_price, currentPrice)} vs current
              </span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
