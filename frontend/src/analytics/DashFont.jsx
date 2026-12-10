// The font list of a dashboard (Theme tab) and of a visual's title (Format): built-in kinds, the computer's usual
// fonts, the fonts added to this server, and "Add a font…", as in the Designer.
import { useState } from 'react';
import { FontsDialog, useFonts } from '../fonts.jsx';
import { COMMON_FONTS, KIND_FONTS, fontCss } from './dashFonts.js';

const KIND_NAMES = { sans: 'Sans', serif: 'Serif', mono: 'Monospace', rounded: 'Rounded' };

export default function DashFont({ value, onChange, auto = 'App look', label = 'Font' }) {
  const list = useFonts();
  const [adding, setAdding] = useState(false);
  const own = [...new Set(list.map((f) => f.family))];
  const known = value && (KIND_FONTS[value] || COMMON_FONTS.includes(value) || own.includes(value));
  const option = (id, name = id) => <option key={id} value={id} style={{ fontFamily: fontCss(id) }}>{name}</option>;
  return (
    <>
      <select className="dash-font" aria-label={label} title={label} value={value || ''} style={value ? { fontFamily: fontCss(value) } : undefined}
        onChange={(e) => { if (e.target.value === '+add') setAdding(true); else onChange(e.target.value || undefined); }}>
        <option value="">{auto}</option>
        {value && !known && <option value={value}>{value} (file not added)</option>}
        {own.length > 0 && <optgroup label="Own fonts">{own.map((name) => option(name))}</optgroup>}
        <optgroup label="Kinds">{Object.keys(KIND_FONTS).map((id) => option(id, KIND_NAMES[id]))}</optgroup>
        <optgroup label="Fonts">{COMMON_FONTS.filter((name) => !own.includes(name)).map((name) => option(name))}</optgroup>
        <option value="+add">＋ Add a font…</option>
      </select>
      {adding && <FontsDialog onClose={() => setAdding(false)} onAdded={onChange} />}
    </>
  );
}
