// The own fonts of this server in the browser: asked for once, loaded for the page. An embedded dashboard has no
// sign-in, so it hands in its own way of asking (setFontSource).
import { useEffect, useSyncExternalStore } from 'react';

let source = {
  list: async () => {
    const answer = await fetch('/api/fonts', { credentials: 'same-origin' });
    if (!answer.ok) throw new Error(`HTTP ${answer.status}`);
    return answer.json();
  },
  file: (id) => fetch(`/api/fonts/${id}/file`, { credentials: 'same-origin' }),
};
let fonts = [];
let asked = false;
const listeners = new Set();
const loaded = new Set();                        // font ids the browser has
const tell = () => listeners.forEach((fn) => fn());

export function setFontSource(next) { source = next; }

export function setFonts(list) {
  fonts = list || [];
  for (const font of fonts) {
    if (loaded.has(font.id) || typeof FontFace === 'undefined') continue;
    loaded.add(font.id);
    source.file(font.id).then((answer) => { if (!answer.ok) throw new Error('font'); return answer.arrayBuffer(); })
      .then((bytes) => new FontFace(font.family, bytes, { weight: font.style.startsWith('bold') ? '700' : '400', style: /italic/i.test(font.style) ? 'italic' : 'normal' }).load())
      .then((face) => { document.fonts.add(face); fonts = [...fonts]; tell(); })   // charts draw again with the font
      .catch(() => loaded.delete(font.id));
  }
  tell();
}

/** A right-to-left own font (Nastaliq needs taller lines than 1.2, as in the PDF). */
export const isRightToLeft = (family) => fonts.some((font) => font.family === family && font.rightToLeft);

/** The own fonts; wanted=false: do not ask the server for them. */
export function useFonts(wanted = true) {
  useEffect(() => {
    if (asked || !wanted) return;
    asked = true;
    source.list().then((data) => setFonts(data.fonts)).catch(() => { asked = false; });
  }, [wanted]);
  return useSyncExternalStore((fn) => { listeners.add(fn); return () => listeners.delete(fn); }, () => fonts);
}
