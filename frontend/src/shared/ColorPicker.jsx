// A colour button with a palette, like the ones people know from office programs: the page's colours with lighter and
// darker steps, the standard colours, the ones used last, "More colours…" and "No colour". Value: '#rrggbb', 'none'
// (only with `none`) or undefined (the automatic look).
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import './colorPicker.css';

const HEX = /^#[0-9a-f]{6}$/i;
const BASE = ['#ffffff', '#000000', '#e7e6e6', '#14285a', '#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#6250d6', '#e34948'];
const BASE_NAMES = ['White', 'Black', 'Grey', 'Navy', 'Blue', 'Orange', 'Green', 'Gold', 'Violet', 'Red'];
const STANDARD = [['#c00000', 'Dark red'], ['#ff0000', 'Red'], ['#ffc000', 'Orange'], ['#ffff00', 'Yellow'], ['#92d050', 'Light green'],
  ['#00b050', 'Green'], ['#00b0f0', 'Light blue'], ['#0070c0', 'Blue'], ['#002060', 'Dark blue'], ['#7030a0', 'Purple']];
const RECENT_KEY = 'colour-recent';

const mix = (hex, other, part) => `#${[1, 3, 5].map((i) => {
  const a = parseInt(hex.slice(i, i + 2), 16); const b = parseInt(other.slice(i, i + 2), 16);
  return Math.round(a + (b - a) * part).toString(16).padStart(2, '0');
}).join('')}`;
// five steps under each base colour: light to dark (white only gets darker, black only lighter)
const steps = (hex, i) => (i === 0 || i === 2 ? [0.05, 0.15, 0.25, 0.35, 0.5].map((p) => mix(hex, '#000000', p))
  : i === 1 ? [0.5, 0.35, 0.25, 0.15, 0.05].map((p) => mix(hex, '#ffffff', p))
    : [[0.8, '#ffffff'], [0.6, '#ffffff'], [0.4, '#ffffff'], [0.25, '#000000'], [0.5, '#000000']].map(([p, to]) => mix(hex, to, p)));
const STEP_NAMES = ['lightest', 'lighter', 'light', 'dark', 'darker'];

function readRecent() {
  try { return JSON.parse(localStorage.getItem(RECENT_KEY) || '[]').filter((c) => HEX.test(c)).slice(0, 10); } catch { return []; }
}
function keepRecent(color) {
  try { localStorage.setItem(RECENT_KEY, JSON.stringify([color, ...readRecent().filter((c) => c !== color)].slice(0, 10))); } catch { /* private mode */ }
}

function Cell({ color, name, value, onPick }) {
  return <button type="button" className={`cp-cell ${value?.toLowerCase() === color ? 'on' : ''}`} style={{ background: color }} title={`${name} ${color}`} aria-label={`${name} ${color}`} onClick={() => onPick(color)} />;
}

function Palette({ at, value, none, auto, onPick, onLive, onClose }) {
  const box = useRef(null);
  const [place, setPlace] = useState({ left: 0, top: -9999 });
  const [recent] = useState(readRecent);
  const [hex, setHex] = useState(HEX.test(value || '') ? value : '');
  useLayoutEffect(() => {
    const put = () => {
      const from = at.current?.getBoundingClientRect(); const own = box.current?.getBoundingClientRect();
      if (!from || !own) return;
      const below = from.bottom + 4 + own.height <= window.innerHeight - 6;
      setPlace({ left: Math.max(6, Math.min(from.left, window.innerWidth - own.width - 6)), top: below ? from.bottom + 4 : Math.max(6, from.top - own.height - 4) });
    };
    put();
    box.current?.querySelector('.cp-cell.on, .cp-wide')?.focus({ preventScroll: true });
    window.addEventListener('scroll', put, true); window.addEventListener('resize', put);
    return () => { window.removeEventListener('scroll', put, true); window.removeEventListener('resize', put); };
  }, [at]);
  useEffect(() => {
    const away = (event) => { if (!box.current?.contains(event.target) && !at.current?.contains(event.target)) onClose(); };
    const key = (event) => {
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); onClose(); at.current?.focus(); return; }
      const step = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -10, ArrowDown: 10 }[event.key];
      if (!step || !event.target.classList?.contains('cp-cell')) return;
      event.preventDefault();
      const cells = [...box.current.querySelectorAll('.cp-cell')];
      cells[cells.indexOf(event.target) + step]?.focus();
    };
    document.addEventListener('mousedown', away); document.addEventListener('keydown', key, true);
    return () => { document.removeEventListener('mousedown', away); document.removeEventListener('keydown', key, true); };
  }, [at, onClose]);
  const tryHex = (text) => {
    setHex(text);
    const full = text.startsWith('#') ? text : `#${text}`;
    if (HEX.test(full)) onLive(full.toLowerCase());
  };
  return createPortal(
    <div ref={box} className="cp" role="dialog" aria-label="Colours" style={place}>
      {auto && <button type="button" className={`cp-wide ${!value ? 'on' : ''}`} onClick={() => onPick(undefined)}><i className="cp-auto" />{auto}</button>}
      {none && <button type="button" className={`cp-wide ${value === 'none' ? 'on' : ''}`} onClick={() => onPick('none')}><i className="cp-none" />{none}</button>}
      <b className="cp-head">Theme colours</b>
      <div className="cp-grid">
        {BASE.map((c, i) => <Cell key={c} color={c} name={BASE_NAMES[i]} value={value} onPick={onPick} />)}
        {STEP_NAMES.map((step, row) => BASE.map((c, i) => <Cell key={`${c}${step}`} color={steps(c, i)[row]} name={`${BASE_NAMES[i]}, ${step}`} value={value} onPick={onPick} />))}
      </div>
      <b className="cp-head">Standard colours</b>
      <div className="cp-grid">{STANDARD.map(([c, name]) => <Cell key={c} color={c} name={name} value={value} onPick={onPick} />)}</div>
      {recent.length > 0 && <><b className="cp-head">Used last</b><div className="cp-grid">{recent.map((c) => <Cell key={c} color={c} name="Used last" value={value} onPick={onPick} />)}</div></>}
      <div className="cp-more">
        <label className="cp-wide"><i className="cp-wheel" />More colours…
          <input type="color" value={HEX.test(value || '') ? value : '#2a78d6'} onChange={(e) => { setHex(e.target.value); onLive(e.target.value); }} aria-label="More colours" />
        </label>
        <input className="cp-hex" value={hex} placeholder="#1a2b3c" maxLength={7} spellCheck={false} aria-label="Colour code" onChange={(e) => tryHex(e.target.value.trim())}
          onKeyDown={(e) => { if (e.key === 'Enter') onClose(); }} />
      </div>
    </div>, document.body);
}

/** label: what it colours (tooltip). icon: a letter or a picture drawn over the colour bar. wide: a row with the name of the colour. */
export default function ColorPicker({ value, onChange, label, icon, auto = 'Automatic', none = '', wide = false, disabled = false }) {
  const at = useRef(null);
  const [open, setOpen] = useState(false);
  const close = useRef(() => setOpen(false));
  const pick = (color) => { if (HEX.test(color || '')) keepRecent(color); onChange(color); setOpen(false); at.current?.focus(); };
  const said = !value ? auto : value === 'none' ? none : value;
  return (
    <>
      <button ref={at} type="button" className={`cp-btn ${wide ? 'wide' : ''}`} disabled={disabled} aria-haspopup="dialog" aria-expanded={open} title={`${label}: ${said}`} aria-label={`${label}: ${said}`} onClick={() => setOpen(!open)}>
        {icon && <span className="cp-ico" aria-hidden="true">{icon}</span>}
        <i className={`cp-bar ${!value ? 'cp-auto' : value === 'none' ? 'cp-none' : ''}`} style={HEX.test(value || '') ? { background: value } : undefined} />
        {wide && <span className="cp-said">{said}</span>}
        <span className="cp-caret" aria-hidden="true">▾</span>
      </button>
      {open && <Palette at={at} value={value} none={none} auto={auto} onPick={pick} onLive={onChange} onClose={close.current} />}
    </>
  );
}

/** A box to type a number in, with − and +. Empty = automatic (undefined). */
export function NumberBox({ value, onChange, min, max, step = 1, unit = '', label, placeholder = 'Auto', start }) {
  const [text, setText] = useState(null);                    // what is being typed (null = shows the value)
  const set = (n) => { setText(null); onChange(Math.max(min, Math.min(max, n))); };
  const from = value ?? start ?? min;
  return (
    <span className="nb">
      <button type="button" tabIndex={-1} aria-label={`${label}: less`} onClick={() => set(from - step)}>−</button>
      <input inputMode="numeric" aria-label={label} title={`${label} (${min} to ${max}${unit})`} placeholder={placeholder} value={text ?? (value ?? '')}
        onFocus={(e) => e.target.select()}
        onChange={(e) => {
          const raw = e.target.value.replace(/[^\d-]/g, ''); setText(raw);
          if (raw === '') onChange(undefined);
          else if (Number.isFinite(Number(raw)) && Number(raw) >= min && Number(raw) <= max) onChange(Number(raw));
        }}
        onBlur={() => { if (text != null && text !== '' && Number.isFinite(Number(text))) set(Number(text)); else setText(null); }}
        onKeyDown={(e) => {
          if (e.key === 'Enter') e.currentTarget.blur();
          if (e.key === 'ArrowUp') { e.preventDefault(); set(from + step); }
          if (e.key === 'ArrowDown') { e.preventDefault(); set(from - step); }
        }} />
      {unit && value != null && <small>{unit}</small>}
      <button type="button" tabIndex={-1} aria-label={`${label}: more`} onClick={() => set(from + step)}>+</button>
    </span>
  );
}
