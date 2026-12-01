// PixelFX motion, written by hand (no library). Loaded once by the navigation bar, so every page has it:
//  - 3D tilt: cards turn toward the pointer and a pixel spotlight follows it (.fx-tilt, or any [data-tilt]);
//  - rise: cards fold up into place in 3D the first time they scroll into view (.fx-rise);
// Everything is off with prefers-reduced-motion, and on touch screens the tilt is off (no hover there).
import './motion3d.css';

const TILT = '.fx-tilt, [data-tilt]';
const MAX_TURN = 9;   // degrees

const calm = () => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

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
    const turn = Number(current.dataset.tilt) || MAX_TURN;
    current.style.setProperty('--rx', `${((0.5 - y) * turn).toFixed(2)}deg`);
    current.style.setProperty('--ry', `${((x - 0.5) * turn).toFixed(2)}deg`);
    current.style.setProperty('--mx', `${(x * 100).toFixed(1)}%`);
    current.style.setProperty('--my', `${(y * 100).toFixed(1)}%`);
  };
  const release = (card) => {
    if (!card) return;
    card.classList.remove('fx-tilting');
    card.style.removeProperty('--rx'); card.style.removeProperty('--ry');
  };
  document.addEventListener('pointermove', (event) => {
    if (event.pointerType !== 'mouse' || calm()) return;
    const card = event.target instanceof Element ? event.target.closest(TILT) : null;
    if (card !== current) { release(current); current = card; if (card) card.classList.add('fx-tilting'); }
    if (!card) return;
    last = event;
    if (!frame) frame = requestAnimationFrame(apply);
  }, { passive: true });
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
    root.querySelectorAll?.('.fx-rise:not(.fx-risen)').forEach((node, index) => {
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
