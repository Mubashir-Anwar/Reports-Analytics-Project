// PixelFX motion, written by hand (no library). Loaded once by the navigation bar, so every page has it:
//  - 3D tilt: cards turn toward the pointer and a pixel spotlight follows it (.fx-tilt, or any [data-tilt]);
//  - rise: cards fold up into place in 3D the first time they scroll into view (.fx-rise);
//  - the same two for the cards of every app, by their own class names (AUTO_TILT, AUTO_RISE below), so a screen
//    gets the 3D look without adding classes; motion3d.css also gives the report page, the preview and the dialogs
//    their depth and a short 3D fold-in.
// Everything is off with prefers-reduced-motion, and on touch screens the tilt is off (no hover there).
import './motion3d.css';

const TILT = '.fx-tilt, [data-tilt]';
const MAX_TURN = 9;   // degrees

// Cards of the apps that turn toward the pointer. Not cards with form fields in them (typing in a turning card
// is hard), and not dashboard tiles while they are being moved (Edit).
export const AUTO_TILT = [
  '.dash:not(.editing) .tile',                         // Analytics: dashboard visuals
  '.bi-kpi', '.bi-dash-card',                          // Analytics start page
  '.q-home-card',                                      // Query: data source cards
  '.start-card', '.pat-cards > *', '.sg-card',         // Designer: start cards, layout gallery
  '.hm-part', '.srv-card', '.report-card', '.own-card', '.col-card', '.delivery-card',
  '.adm-tile', '.fd-tile',
  ':is(.adm-new, .srv-new) .card:not(:has(input, select, textarea))',   // Admin and Server cards without fields
].join(', ');

// Panels that fold up into place the first time they are seen.
export const AUTO_RISE = [
  '.dash .tile', '.model-table',
  '.adm-new .card', '.srv-new .card',
  '.q-home-card', '.setup .card.seg',
].join(', ');

const calm = () => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
const typing = (node) => node instanceof Element && Boolean(node.closest('input, select, textarea, [contenteditable="true"]'));

function installTilt() {
  let current = null;
  let frame = 0;
  let last = null;
  const apply = () => {
    frame = 0;
    if (!current || !last) return;
    const box = current.getBoundingClientRect();
    const x = Math.min(1, Math.max(0, (last.clientX - box.left) / box.width));
    const y = Math.min(1, Math.max(0, (last.clientY - box.top) / box.height));
    // big cards turn less: a chart 900 px wide turns about 3°, a small card the full 9°
    const turn = Number(current.dataset.tilt) || Math.min(MAX_TURN, 2600 / Math.max(box.width, 1));
    current.style.setProperty('--rx', `${((0.5 - y) * turn).toFixed(2)}deg`);
    current.style.setProperty('--ry', `${((x - 0.5) * turn).toFixed(2)}deg`);
    current.style.setProperty('--mx', `${(x * 100).toFixed(1)}%`);
    current.style.setProperty('--my', `${(y * 100).toFixed(1)}%`);
  };
  const release = (card) => {
    if (!card) return;
    card.classList.remove('fx-tilting');
    card.style.removeProperty('--rx'); card.style.removeProperty('--ry');
    if (card.classList.contains('fx-auto')) {
      card.classList.add('fx-settling');        // glide back flat, then forget
      setTimeout(() => card.classList.remove('fx-settling', 'fx-auto'), 520);
    }
  };
  const find = (target) => {
    if (!(target instanceof Element)) return null;
    const own = target.closest(TILT);
    if (own) return own;
    const auto = target.closest(AUTO_TILT);
    if (auto) auto.classList.add('fx-auto');
    return auto;
  };
  document.addEventListener('pointermove', (event) => {
    if (event.pointerType !== 'mouse' || calm()) return;
    // a pressed button (dragging, selecting text) or a field being used: the card stays still
    const card = event.buttons || typing(event.target) ? null : find(event.target);
    if (card !== current) { release(current); current = card; if (card) card.classList.add('fx-tilting'); }
    if (!card) return;
    last = event;
    if (!frame) frame = requestAnimationFrame(apply);
  }, { passive: true });
  document.addEventListener('pointerdown', () => { release(current); current = null; }, { passive: true });
  document.addEventListener('pointerleave', () => { release(current); current = null; });
  window.addEventListener('blur', () => { release(current); current = null; });
}

function installRise() {
  if (!('IntersectionObserver' in window)) return;
  const seen = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      entry.target.classList.add('fx-risen');
      seen.unobserve(entry.target);
    }
  }, { rootMargin: '0px 0px -6% 0px' });
  const watch = (root) => {
    if (!root.querySelectorAll) return;
    const found = [...root.querySelectorAll('.fx-rise:not(.fx-risen)')];
    for (const node of root.querySelectorAll(AUTO_RISE)) {
      if (node.dataset.fxRose) continue;           // once per element: a later re-render does not fold it again
      node.dataset.fxRose = '1';
      node.classList.add('fx-rise');
      found.push(node);
    }
    found.forEach((node, index) => {
      if (calm()) { node.classList.add('fx-risen'); return; }
      node.style.setProperty('--rise-i', String(index % 8));
      seen.observe(node);
    });
  };
  watch(document);
  new MutationObserver((changes) => {
    for (const change of changes) change.addedNodes.forEach((node) => { if (node.nodeType === 1) watch(node.parentElement || node); });
  }).observe(document.body, { childList: true, subtree: true });
}

let installed = false;
export function installMotion() {
  if (installed || typeof window === 'undefined' || !document.body) return;
  installed = true;
  installTilt();
  installRise();
}

if (typeof window !== 'undefined') {
  if (document.body) installMotion();
  else window.addEventListener('DOMContentLoaded', installMotion, { once: true });
}
