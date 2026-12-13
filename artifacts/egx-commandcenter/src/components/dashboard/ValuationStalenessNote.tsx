import { AlertTriangle } from 'lucide-react';
import { useSnapshot } from '@/providers/SnapshotProvider';

/**
 * The fair values on this page are computed on the price panel.
 *
 * When that panel stops before the last closed session the numbers are still
 * worth showing, but never as current: this line says what the Telegram brief
 * says, in the same words. Silence and "current" must not read the same to the
 * person looking at the page, which is exactly how a missing Thursday session
 * went unnoticed until the valuation run died.
 */
export default function ValuationStalenessNote() {
  const { snapshot } = useSnapshot();
  const panel = snapshot?.valuation_panel;

  if (!panel?.behind) return null;

  const last = panel.panel_last_session ?? '?';
  const missing = panel.missing_sessions ?? [];
  const line = `التقييم مبني على أسعار ${last}، ناقص ${missing.length} جلسة (${missing[0] ?? '?'}) — مش آخر جلسة`;

  return (
    <div
      id="valuation-staleness"
      dir="rtl"
      title={panel.reason || undefined}
      className="flex items-center gap-2 rounded-xl px-4 py-2.5"
      style={{
        backgroundColor: 'rgba(240,180,41,0.10)',
        border: '1px solid rgba(240,180,41,0.35)',
      }}
    >
      <AlertTriangle size={13} style={{ color: '#f0b429', flexShrink: 0 }} />
      <span style={{ fontSize: '12px', color: '#f0b429', lineHeight: 1.6 }}>{line}</span>
    </div>
  );
}
