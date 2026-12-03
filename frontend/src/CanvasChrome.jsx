// The new look's canvas helpers: the panel rail on the left edge (Files, Outline, Palette, Properties — the old
// View → Panels buttons) and the zoom pill at the bottom of the page (the old View → Zoom and Canvas buttons).
import { useEffect, useRef, useState } from 'react';
import { ZOOM_LIMITS, clampZoom } from './designModel.js';

const PANELS = [
  ['explorer', 'Files', 'M3 6h6l2 2h10v11H3zM3 10h18', 'Repository explorer: Workspace, Server and Data Adapters'],
  ['outline', 'Outline', 'M5 6h14M9 12h10M9 18h10M5 12h.01M5 18h.01', 'Outline of the report: bands and elements in print order'],
  ['palette', 'Palette', 'M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z', 'Palette of elements: drag one onto a band'],
  ['properties', 'Properties', 'M4 7h9M17 7h3M4 17h3M11 17h9M15 5v4M9 15v4', 'Properties of what is selected'],
];
const DEFAULT_SIDE = { explorer: 'left', outline: 'left', palette: 'right', properties: 'right' };
const narrow = () => typeof window !== 'undefined' && window.matchMedia('(max-width: 1100px)').matches;

export function PanelRail({ panels, setPanels, drawer, setDrawer, panelSide }) {
  const sideOf = (name) => panelSide?.(name) || DEFAULT_SIDE[name];
  const on = (name) => (narrow() ? drawer === sideOf(name) : panels[name]);
  const toggle = (name) => {
    if (narrow()) { setDrawer(drawer === sideOf(name) ? null : sideOf(name)); return; }
    setDrawer(null);
    setPanels((p) => ({ ...p, [name]: !p[name] }));
  };
  return (
    <nav className="panel-rail" aria-label="Panels">
      {PANELS.map(([name, label, path, title]) => (
        <button key={name} type="button" className={on(name) ? 'on' : ''} aria-pressed={on(name)} title={`${title} (${on(name) ? 'click to hide' : 'click to show'})`} onClick={() => toggle(name)}>
          <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={path} /></svg>
          <span>{label}</span>
        </button>
      ))}
    </nav>
  );
}

const PILL_KEY = 'zoom-pill';
const IDLE_MS = 2500;
const readPill = () => { try { return JSON.parse(localStorage.getItem(PILL_KEY) || '{}') || {}; } catch { return {}; } };
const keepPill = (value) => { try { localStorage.setItem(PILL_KEY, JSON.stringify(value)); } catch { /* storage off */ } };

/** Zoom and canvas switches. It keeps out of the way: in the bottom-right corner (away from the page), small and faint
 *  while nobody uses it, full again on hover or focus. Pin keeps it full; the grip drags it anywhere over the canvas
 *  (arrow keys move it too; a double-click on the grip puts it back in the corner). Both are remembered. */
export function ZoomPill({ zoom, setZoom, prefs, setPrefs }) {
  const flip = (key) => setPrefs((p) => ({ ...p, [key]: !p[key] }));
  const toggles = [['showGrid', 'Grid', 'Show the grid'], ['snapGrid', 'Snap', 'Snap to grid (hold Alt while dragging to move freely)'], ['smartGuides', 'Guides', 'Smart guides: snap to the edges and centers of other elements'], ['showRulers', 'Rulers', 'Rulers']];
  const [saved, setSaved] = useState(readPill);
  const [awake, setAwake] = useState(true);
  const box = useRef(null);
  const timer = useRef(0);
  const pinned = Boolean(saved.pinned);
  const save = (change) => setSaved((now) => { const next = { ...now, ...change }; keepPill(next); return next; });

  const rest = () => { clearTimeout(timer.current); timer.current = setTimeout(() => setAwake(false), IDLE_MS); };
  const wake = () => { clearTimeout(timer.current); setAwake(true); };
  useEffect(() => { rest(); return () => clearTimeout(timer.current); }, [zoom]);

  // the pill's place inside the canvas pane, kept inside it
  const place = (left, top) => {
    const pill = box.current; const pane = pill?.parentElement;
    if (!pill || !pane) return null;
    return { left: Math.max(4, Math.min(pane.clientWidth - pill.offsetWidth - 4, left)),
      top: Math.max(4, Math.min(pane.clientHeight - pill.offsetHeight - 4, top)) };
  };
  const startDrag = (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    const pill = box.current;
    const from = { x: event.clientX, y: event.clientY, left: pill.offsetLeft, top: pill.offsetTop };
    const move = (e) => { const at = place(from.left + e.clientX - from.x, from.top + e.clientY - from.y); if (at) setSaved((now) => ({ ...now, at })); };
    const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); setSaved((now) => { keepPill(now); return now; }); };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
  };
  const nudge = (event) => {
    const step = { ArrowLeft: [-16, 0], ArrowRight: [16, 0], ArrowUp: [0, -16], ArrowDown: [0, 16] }[event.key];
    if (!step) return;
    event.preventDefault();
    const pill = box.current;
    const at = place(pill.offsetLeft + step[0], pill.offsetTop + step[1]);
    if (at) save({ at });
  };
  const style = saved.at ? { left: saved.at.left, top: saved.at.top, right: 'auto', bottom: 'auto' } : undefined;
  const quiet = !awake && !pinned;

  return (
    <div ref={box} className={`zoom-pill ${quiet ? 'quiet' : ''} ${saved.at ? 'moved' : ''}`} role="toolbar" aria-label="Zoom and canvas" style={style}
      onPointerEnter={wake} onPointerLeave={rest} onFocus={wake} onBlur={rest}>
      <button type="button" className="zp-grip" aria-label="Move the zoom bar (arrow keys; double-click: back to the corner)" title="Drag to move · double-click: back to the corner"
        onPointerDown={startDrag} onKeyDown={nudge} onDoubleClick={() => save({ at: null })}>
        <svg viewBox="0 0 10 16" width="8" height="14" aria-hidden="true"><g fill="currentColor"><circle cx="2" cy="3" r="1.3" /><circle cx="8" cy="3" r="1.3" /><circle cx="2" cy="8" r="1.3" /><circle cx="8" cy="8" r="1.3" /><circle cx="2" cy="13" r="1.3" /><circle cx="8" cy="13" r="1.3" /></g></svg>
      </button>
      <button type="button" className="zp-more" aria-label="Zoom out" title="Zoom out (Ctrl −)" onClick={() => setZoom((z) => clampZoom(z - ZOOM_LIMITS.step))}>−</button>
      <button type="button" className="zp-pct" title="Back to 100% (Ctrl 0)" onClick={() => setZoom(1)}>{Math.round(zoom * 100)}%</button>
      <button type="button" className="zp-more" aria-label="Zoom in" title="Zoom in (Ctrl +)" onClick={() => setZoom((z) => clampZoom(z + ZOOM_LIMITS.step))}>+</button>
      <span className="zp-sep zp-more" aria-hidden="true" />
      {toggles.map(([key, label, title]) => (
        <button key={key} type="button" className={`zp-flag zp-more ${prefs[key] ? 'on' : ''}`} aria-pressed={Boolean(prefs[key])} title={title} onClick={() => flip(key)}>{label}</button>
      ))}
      <button type="button" className={`zp-pin zp-more ${pinned ? 'on' : ''}`} aria-pressed={pinned} aria-label={pinned ? 'Unpin: fade when not in use' : 'Pin: always show in full'}
        title={pinned ? 'Pinned: always shown in full (click to let it fade when not in use)' : 'Pin: always show in full'} onClick={() => save({ pinned: !pinned })}>
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M9 4h6l-1 5 3 3v2H7v-2l3-3zM12 14v6" /></svg>
      </button>
    </div>
  );
}
