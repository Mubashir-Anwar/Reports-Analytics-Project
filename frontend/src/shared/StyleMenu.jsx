// The page styles (Unikrew, PixelFX, Studio, Bold) for every page; picked in the Look menu of the navigation bar.
// The choice follows the user (kept on the server, and in this browser so it shows at once); "Default" goes back to
// what the admin chose for everyone (Admin → Name & look). Day / night and the Theme menu work with every style.
import { useEffect, useRef, useState } from 'react';
import '../../../ui/brand/theme.js';
import { saveMyStyle } from './session.js';

const LOOK = window.ReportingLook;

export function useStyle() {
  const [now, setNow] = useState(LOOK.readStyle);
  useEffect(() => LOOK.subscribeStyle(setNow), []);
  return now;
}

/** A tiny hand-drawn page in each style (SVG, colours from the style itself, not from the page). */
export function StylePreview({ id }) {
  if (id === 'unikrew') {
    return (
      <svg className="st-prev" viewBox="0 0 120 72" aria-hidden="true">
        <rect width="120" height="72" rx="8" fill="#f4f5f8" />
        <rect x="0" y="0" width="120" height="13" fill="#06101f" />
        <rect x="6" y="4" width="10" height="5" rx="1" fill="#ffffff" /><rect x="11" y="4" width="5" height="2.4" fill="#fdb61a" />
        <rect x="24" y="5" width="12" height="3" rx="1.5" fill="#fdb61a" /><rect x="40" y="5" width="12" height="3" rx="1.5" fill="#a7b2c7" />
        <rect x="8" y="19" width="66" height="46" rx="8" fill="#ffffff" stroke="#e1e5ec" />
        <rect x="14" y="25" width="26" height="5" rx="2.5" fill="none" stroke="#cdd3de" />
        <rect x="14" y="34" width="40" height="4" rx="2" fill="#0a1a34" />
        <path d="M14 58 Q26 46 36 52 T58 42 L68 44" fill="none" stroke="#2f6bff" strokeWidth="2" strokeLinecap="round" />
        <rect x="80" y="19" width="32" height="21" rx="8" fill="#0a1a34" />
        <circle cx="96" cy="29.5" r="6" fill="none" stroke="#fdb61a" strokeWidth="2" strokeDasharray="22 16" />
        <rect x="80" y="45" width="32" height="10" rx="5" fill="#fdb61a" /><rect x="86" y="49" width="16" height="2" rx="1" fill="#0a1a34" />
      </svg>
    );
  }
  if (id === 'studio') {
    return (
      <svg className="st-prev" viewBox="0 0 120 72" aria-hidden="true">
        <rect width="120" height="72" rx="8" fill="#f7f7f5" />
        <rect x="0" y="0" width="120" height="12" rx="0" fill="#ffffff" /><path d="M0 12h120" stroke="#e6e6e1" />
        <circle cx="8" cy="6" r="2.4" fill="#d4480b" /><rect x="14" y="4.5" width="18" height="3" rx="1.5" fill="#c9cac4" />
        <rect x="8" y="19" width="66" height="45" rx="6" fill="#ffffff" stroke="#e6e6e1" />
        <path d="M14 54 L26 46 L36 49 L48 36 L58 40 L68 28" fill="none" stroke="#d4480b" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
        <rect x="14" y="25" width="22" height="3" rx="1.5" fill="#16181d" />
        <rect x="80" y="19" width="32" height="20" rx="6" fill="#ffffff" stroke="#e6e6e1" />
        <rect x="85" y="25" width="14" height="3" rx="1.5" fill="#9a9ea8" /><rect x="85" y="31" width="20" height="4" rx="2" fill="#16181d" />
        <rect x="80" y="44" width="32" height="20" rx="6" fill="#ffffff" stroke="#e6e6e1" />
        <rect x="85" y="50" width="22" height="8" rx="4" fill="#d4480b" />
      </svg>
    );
  }
  if (id === 'bold') {
    return (
      <svg className="st-prev" viewBox="0 0 120 72" aria-hidden="true">
        <rect width="120" height="72" rx="12" fill="#fff8e7" />
        <rect x="0" y="0" width="120" height="13" fill="#111111" />
        <rect x="6" y="3.5" width="16" height="6" rx="3" fill="#ffd23f" /><rect x="26" y="4.5" width="12" height="4" rx="2" fill="#5c5c5c" />
        <rect x="7" y="19" width="50" height="46" rx="12" fill="#c6f432" stroke="#111" strokeWidth="2" />
        <text x="14" y="44" fontFamily="Segoe UI, Arial, sans-serif" fontWeight="900" fontSize="20" fill="#111">Aa</text>
        <rect x="14" y="51" width="28" height="6" rx="3" fill="#111" />
        <rect x="62" y="19" width="51" height="21" rx="12" fill="#ff7ac6" stroke="#111" strokeWidth="2" />
        <rect x="62" y="44" width="51" height="21" rx="12" fill="#6cc6ff" stroke="#111" strokeWidth="2" />
        <rect x="70" y="50" width="26" height="9" rx="4.5" fill="#e6005c" />
      </svg>
    );
  }
  const cells = [[0, 3], [1, 5], [2, 4], [3, 7], [4, 6]];
  return (
    <svg className="st-prev" viewBox="0 0 120 72" aria-hidden="true">
      <rect width="120" height="72" fill="#f6f7fb" />
      <rect x="0" y="0" width="120" height="12" fill="#0f1b2d" />
      <rect x="5" y="4" width="4" height="4" fill="#7b8cff" /><rect x="11" y="4" width="4" height="4" fill="#ffd84d" />
      <rect x="10" y="20" width="66" height="44" fill="#ffffff" stroke="#12131a" strokeWidth="1.5" />
      {cells.map(([col, h]) => Array.from({ length: h }, (_, row) => (
        <rect key={`${col}-${row}`} x={16 + col * 11} y={56 - row * 4.6} width="8" height="3.6" fill="#3355ff" />
      )))}
      <rect x="82" y="20" width="30" height="20" fill="#ffffff" stroke="#12131a" strokeWidth="1.5" />
      <rect x="85" y="24" width="3" height="3" fill="#3355ff" /><rect x="90" y="24" width="16" height="3" fill="#12131a" />
      <rect x="82" y="44" width="30" height="20" fill="#3355ff" /><rect x="84" y="46" width="30" height="20" fill="none" stroke="#12131a" strokeWidth="1.5" />
    </svg>
  );
}

const ICON = 'M4 5.5A1.5 1.5 0 0 1 5.5 4h13A1.5 1.5 0 0 1 20 5.5v4A1.5 1.5 0 0 1 18.5 11h-13A1.5 1.5 0 0 1 4 9.5zM4 15.5A1.5 1.5 0 0 1 5.5 14H10a1.5 1.5 0 0 1 1.5 1.5v3A1.5 1.5 0 0 1 10 20H5.5A1.5 1.5 0 0 1 4 18.5zM15 17a3 3 0 1 0 6 0 3 3 0 0 0-6 0z';

/** The list of styles with previews; used in the navigation bar and on its own (Admin shows the same cards). */
export function StyleChoices({ value, onPick, fallback, showDefault = true }) {
  return (
    <div className="st-list" role="radiogroup" aria-label="Page style">
      {LOOK.STYLES.map((item) => (
        <button key={item.id} type="button" role="radio" aria-checked={value === item.id} className={`st-card ${value === item.id ? 'on' : ''}`}
          data-style-id={item.id} onClick={() => onPick(item.id)}>
          <StylePreview id={item.id} />
          <span className="st-text"><b>{item.label}{fallback === item.id && <em className="st-tag">default</em>}</b><small>{item.text}</small></span>
        </button>
      ))}
      {showDefault && (
        <button type="button" role="radio" aria-checked={value === ''} className={`st-reset ${value === '' ? 'on' : ''}`} data-style-id="" onClick={() => onPick('')}>
          Use the default for everyone{fallback ? ` (${LOOK.STYLES.find((s) => s.id === fallback)?.label || fallback})` : ''}
        </button>
      )}
    </div>
  );
}

export default function StyleMenu() {
  const [open, setOpen] = useState(false);
  const now = useStyle();
  const box = useRef(null);
  useEffect(() => {
    if (!open) return undefined;
    const close = (event) => { if (!box.current?.contains(event.target)) setOpen(false); };
    const escape = (event) => { if (event.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', escape);
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', escape); };
  }, [open]);
  const label = LOOK.STYLES.find((s) => s.id === now.style)?.label || now.style;
  return (
    <div className="st" ref={box}>
      <button type="button" className="fx-icon-btn fx-style-btn" aria-haspopup="dialog" aria-expanded={open} title={`Style: ${label}`} aria-label={`Style: ${label}`}
        onClick={() => setOpen(!open)}>
        <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinejoin="round" aria-hidden="true"><path d={ICON} /></svg>
      </button>
      {open && (
        <div className="st-panel" role="dialog" aria-label="Style">
          <p className="st-head"><b>Style</b><small>Yours on every page and device. Day / night works with each.</small></p>
          <StyleChoices value={now.own} fallback={now.fallback} onPick={(id) => saveMyStyle(id)} />
        </div>
      )}
    </div>
  );
}
