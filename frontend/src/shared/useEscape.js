// Esc closes a dialog: only the top one (the last dialog in the page) and only when nothing inside it used the key
// already (an open dropdown, a code editor's own search…).
import { useEffect, useRef } from 'react';

export function useEscape(onClose, enabled = true) {
  const box = useRef(null);
  const latest = useRef(onClose);
  latest.current = onClose;
  useEffect(() => {
    if (!enabled) return undefined;
    const key = (event) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      const dialogs = [...document.querySelectorAll('[role="dialog"]')];
      if (box.current && dialogs.length && dialogs[dialogs.length - 1] !== box.current && !box.current.contains(dialogs[dialogs.length - 1])) return;
      event.preventDefault();
      latest.current?.();
    };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [enabled]);
  return box;
}
