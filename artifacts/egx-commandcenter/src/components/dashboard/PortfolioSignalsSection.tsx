import { Briefcase } from 'lucide-react';
import { useSnapshot } from '@/providers/SnapshotProvider';

/**
 * His book, outside the trading universe.
 *
 * PHAR, CSAG and IRON are held but never traded by the scanner, so they can
 * never appear in the constitutional signal sections above. This block shows
 * the ones that passed the same chain, marked as held, and — just as important
 * — says so plainly when the pass did not run or ran on an older session.
 * Silence and "no signals" read the same to the person looking at the page.
 */
export default function PortfolioSignalsSection() {
  const { snapshot } = useSnapshot();
  const rows = snapshot?.portfolio_signals ?? [];
  const note = snapshot?.portfolio_signals_note ?? '';
  const notSignalled = snapshot?.portfolio_not_signalled ?? [];

  if (rows.length === 0 && !note && notSignalled.length === 0) return null;

  return (
    <div
      id="portfolio-signals"
      className="rounded-xl scroll-mt-24"
      style={{ backgroundColor: 'var(--card)', border: '1px solid var(--border-subtle)' }}
    >
      <div
        className="flex items-center justify-between px-5 py-3"
        style={{ borderBottom: '1px solid rgba(255,255,255,0.06)' }}
      >
        <div className="flex items-center gap-2">
          <Briefcase size={14} style={{ color: 'var(--signal-buy)' }} />
          <span
            className="font-mono font-bold"
            style={{ fontSize: '10px', color: 'var(--foreground)', letterSpacing: '0.12em' }}
          >
            YOUR BOOK — OUTSIDE THE UNIVERSE
          </span>
        </div>
        <span className="font-mono" style={{ fontSize: '10px', color: 'var(--muted-foreground)' }}>
          {rows.length > 0 ? `${rows.length} ${rows.length === 1 ? 'signal' : 'signals'}` : 'no signals'}
          {notSignalled.length > 0 ? ` · ${notSignalled.length} held, not signalled` : ''}
        </span>
      </div>

      <div className="px-5 py-3 flex flex-col gap-2">
        {rows.map((r) => {
          const entry = Number(r.constitutional_entry_price) || 0;
          const price = Number(r.current_price) || 0;
          const below = Math.abs(Number(r.distance_pct) || 0);
          return (
            <div
              key={r.ticker}
              className="flex items-center gap-3 flex-wrap rounded-lg px-3 py-2"
              style={{ backgroundColor: 'rgba(255,255,255,0.02)', border: '1px solid var(--border-subtle)' }}
            >
              <span className="font-mono font-bold" style={{ fontSize: '13px', color: 'var(--foreground)', width: '86px' }}>
                {r.ticker.replace('.CA', '')}
              </span>
              <span
                className="font-mono font-bold px-1.5 py-0.5 rounded"
                style={{ fontSize: '9px', color: 'var(--signal-buy)', backgroundColor: 'rgba(16,185,129,0.1)' }}
              >
                HELD
              </span>
              <span className="font-mono tabular-nums" style={{ fontSize: '11px', color: 'var(--muted-foreground)' }}>
                price {price.toFixed(2)} &middot; entry {entry.toFixed(2)} &middot; {below.toFixed(1)}% below entry
              </span>
              <span className="font-mono tabular-nums ml-auto" style={{ fontSize: '11px', color: 'var(--muted-foreground)' }}>
                R2 {Number(r.candidate_r2 || 0).toFixed(1)} &middot; score {Number(r.expected_reward_score || 0).toFixed(1)}
              </span>
            </div>
          );
        })}

        {notSignalled.map((r) => {
          const price = r.current_price == null ? null : Number(r.current_price);
          const reason =
            r.unmonitored
              ? `${r.reason}${r.detail ? `: ${r.detail}` : ''}`
              : `R2 ${Number(r.candidate_r2 || 0).toFixed(1)} of 60, score ${Number(
                  r.expected_reward_score || 0,
                ).toFixed(1)} of 35`;
          return (
            <div
              key={`ns-${r.ticker}`}
              title={reason}
              className="flex items-center gap-3 flex-wrap rounded-lg px-3 py-2"
              style={{ backgroundColor: 'rgba(255,255,255,0.02)', border: '1px dashed var(--border-subtle)' }}
            >
              <span className="font-mono font-bold" style={{ fontSize: '13px', color: 'var(--muted-foreground)', width: '86px' }}>
                {r.ticker.replace('.CA', '')}
              </span>
              <span
                className="font-mono font-bold px-1.5 py-0.5 rounded"
                style={{ fontSize: '9px', color: 'var(--muted-foreground)', backgroundColor: 'rgba(255,255,255,0.04)' }}
              >
                HELD
              </span>
              <span className="font-mono tabular-nums" style={{ fontSize: '11px', color: 'var(--muted-foreground)' }}>
                {price != null ? `price ${price.toFixed(2)}` : ''}
              </span>
              <span
                dir="rtl"
                className="font-mono"
                style={{
                  fontSize: '11px',
                  color: 'var(--muted-foreground)',
                  whiteSpace: 'nowrap',
                  flex: '1 0 100%',
                }}
              >
                من أسهمك، مش داخل الإشارات
                {r.candidate_r2 != null ? `: R² ${Number(r.candidate_r2).toFixed(0)} من 60` : ''}
              </span>
            </div>
          );
        })}

        {note ? (
          <div
            className="font-mono rounded-lg px-3 py-2"
            style={{
              fontSize: '11px',
              color: 'var(--muted-foreground)',
              backgroundColor: 'rgba(255,255,255,0.02)',
              border: '1px dashed var(--border-subtle)',
            }}
          >
            {note}
          </div>
        ) : null}
      </div>
    </div>
  );
}
