// The right-click menu of a result (grid, tree and JSON): copy things, filter by them. It opens where the mouse is and
// stays inside the window. items: [[label, keys, run], …]; empty ones are left out.
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

export default function CopyMenu({ at, items, onClose }) {
  const box = useRef(null);
  const [place, setPlace] = useState({ left: at.x, top: at.y });
  useLayoutEffect(() => {
    const { offsetWidth: w, offsetHeight: h } = box.current;
    setPlace({ left: Math.max(8, Math.min(at.x, window.innerWidth - w - 8)), top: Math.max(8, Math.min(at.y, window.innerHeight - h - 8)) });
    box.current.querySelector('button')?.focus({ preventScroll: true });
  }, [at.x, at.y]);
  useEffect(() => {
    const close = (e) => { if (!box.current?.contains(e.target)) onClose(); };
    const key = (e) => {
      if (e.key === 'Escape') { e.stopPropagation(); onClose(); }
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        const all = [...box.current.querySelectorAll('button')];
        const next = all.indexOf(document.activeElement) + (e.key === 'ArrowDown' ? 1 : -1);
        all[(next + all.length) % all.length]?.focus();
      }
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', key);
    document.addEventListener('scroll', close, true);
    window.addEventListener('resize', onClose);
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', key); document.removeEventListener('scroll', close, true); window.removeEventListener('resize', onClose); };
  }, [onClose]);
  return createPortal(
    <div className="qg-menu fixed" role="menu" ref={box} style={place} onContextMenu={(e) => e.preventDefault()}>
      {items.filter(Boolean).map(([label, keys, run]) => (
        <button key={label} type="button" role="menuitem" onMouseDown={(e) => e.preventDefault()} onClick={() => { onClose(); run(); }}>{label}{keys && <kbd>{keys}</kbd>}</button>
      ))}
    </div>, document.body);
}
