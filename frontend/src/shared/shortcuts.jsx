// Keyboard shortcuts on every page (the navigation bar installs them):
//   ?               this list (every page adds its own keys with registerShortcuts)
//   g then h/d/s/q/a/m   go to Home, Designer, Server, Query, Analytics, Admin
//   /               the page's search box
//   Alt+Shift+D     day / night      Alt+Shift+N   the navigation bar (Tab moves through it)
// Single keys never fire while typing in a field. Pages keep their own keys (Ctrl+S, Ctrl+Enter…) and list them here.
import { useEffect, useState, useSyncExternalStore } from 'react';
import { createPortal } from 'react-dom';
import './shortcuts.css';

const GO = { h: ['/home', 'Home'], d: ['/designer', 'Designer'], s: ['/server', 'Server'], q: ['/query', 'Query'], a: ['/analytics', 'Analytics'], m: ['/admin', 'Admin'] };

export const GLOBAL_SHORTCUTS = ['Everywhere', [
  ['?', 'Show these shortcuts'],
  ['/', 'Search on this page'],
  ...Object.entries(GO).map(([key, [, name]]) => [`g  then  ${key}`, `Go to ${name}`]),
  ['Alt + Shift + D', 'Day / night'],
  ['Alt + Shift + N', 'Open the navigation bar (then Tab)'],
  ['Esc', 'Close a dialog or menu'],
]];

// what each page adds: [{ group, keys: [[keys, what], …] }]
let pageGroups = [];
const listeners = new Set();
const emit = () => listeners.forEach((fn) => fn());
/** A page lists its own keys (shown in the ? list). Returns a function that removes them. */
export function registerShortcuts(group, keys) {
  const entry = [group, keys];
  pageGroups = [...pageGroups, entry];
  emit();
  return () => { pageGroups = pageGroups.filter((g) => g !== entry); emit(); };
}
/** React: list this page's keys while the component is shown. */
export function useShortcuts(group, keys) {
  useEffect(() => registerShortcuts(group, keys), [group]); // eslint-disable-line react-hooks/exhaustive-deps
}
const subscribe = (fn) => { listeners.add(fn); return () => listeners.delete(fn); };

const typing = (target) => target instanceof Element
  && (target.closest('input, textarea, select, [contenteditable=""], [contenteditable="true"], .cm-editor, [role="textbox"]') !== null);
const visible = (el) => el && el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden';

let open = false;
const openListeners = new Set();
const setOpen = (value) => { open = value; openListeners.forEach((fn) => fn()); };

function installKeys() {
  let pendingG = 0;
  document.addEventListener('keydown', (event) => {
    if (event.defaultPrevented) return;
    const key = event.key;
    if (event.altKey && event.shiftKey && !event.ctrlKey && !event.metaKey) {
      const code = event.code;
      if (code === 'KeyD') { event.preventDefault(); document.querySelector('[data-shortcut="daynight"]')?.click(); return; }
      if (code === 'KeyN') { event.preventDefault(); document.querySelector('.fx-nav a, .fx-nav button')?.focus(); return; }
    }
    if (event.ctrlKey || event.metaKey || event.altKey || typing(event.target)) { pendingG = 0; return; }
    if (document.querySelector('[role="dialog"][aria-modal="true"], .modal-back') && key !== '?') { pendingG = 0; return; }
    if (key === '?') { event.preventDefault(); setOpen(!open); return; }
    if (pendingG && Date.now() - pendingG < 1200) {
      pendingG = 0;
      const go = GO[key.toLowerCase()];
      if (go) { event.preventDefault(); if (location.pathname !== go[0]) location.assign(go[0]); }
      return;
    }
    if (key === 'g') { pendingG = Date.now(); return; }
    if (key === '/') {
      const box = [...document.querySelectorAll('[data-shortcut="search"], input[type="search"]')].find(visible);
      if (box) { event.preventDefault(); box.focus(); box.select?.(); }
    }
  });
}
let installed = false;
if (typeof window !== 'undefined' && !installed) { installed = true; installKeys(); }

/** The ? list: Everywhere, then this page's groups. Rendered once by the navigation bar. */
export function ShortcutsOverlay() {
  const shown = useSyncExternalStore((fn) => { openListeners.add(fn); return () => openListeners.delete(fn); }, () => open);
  const groups = useSyncExternalStore(subscribe, () => pageGroups);
  const [filter, setFilter] = useState('');
  useEffect(() => {
    if (!shown) return undefined;
    const esc = (event) => { if (event.key === 'Escape') { event.preventDefault(); setOpen(false); } };
    window.addEventListener('keydown', esc);
    return () => window.removeEventListener('keydown', esc);
  }, [shown]);
  if (!shown) return null;
  const words = filter.trim().toLowerCase();
  const all = [GLOBAL_SHORTCUTS, ...groups].map(([group, keys]) => [group, keys.filter(([k, what]) => !words || `${k} ${what} ${group}`.toLowerCase().includes(words))])
    .filter(([, keys]) => keys.length);
  return createPortal(
    <div className="ks-back" onMouseDown={(e) => e.target === e.currentTarget && setOpen(false)}>
      <section className="ks" role="dialog" aria-modal="true" aria-label="Keyboard shortcuts">
        <header>
          <h2><span aria-hidden="true">⌨</span> Keyboard shortcuts</h2>
          <input autoFocus type="search" placeholder="Find a shortcut" value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Find a shortcut" />
          <button type="button" className="ks-close" onClick={() => setOpen(false)} aria-label="Close">✕</button>
        </header>
        <div className="ks-cols">
          {all.map(([group, keys], i) => (
            <div key={group} className="ks-group" style={{ '--i': i }}>
              <h3>{group}</h3>
              <dl>{keys.map(([k, what]) => (
                <div key={`${k}-${what}`}><dt>{k.split(/(\s+then\s+|\s*\+\s*|\s+\/\s+)/).map((part, n) => (/^\s*(\+|then|\/)\s*$/.test(part) ? <span key={n} className="ks-join">{part.trim()}</span> : part.trim() && <kbd key={n}>{part.trim()}</kbd>))}</dt><dd>{what}</dd></div>
              ))}</dl>
            </div>
          ))}
          {!all.length && <p className="ks-none">No shortcut matches “{filter}”.</p>}
        </div>
        <footer>Press <kbd>?</kbd> on any page to open this list · single keys do nothing while you type in a field</footer>
      </section>
    </div>,
    document.body,
  );
}

/** Open the list from a button. */
export const showShortcuts = () => setOpen(true);
