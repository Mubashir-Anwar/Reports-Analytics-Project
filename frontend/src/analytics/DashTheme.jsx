// A dashboard's own theme (edit → Theme tab): the colours of the series, the text, the visuals, the page, the
// Filters pane and its cards. Saved with the dashboard (backend analytics/store.py clean_theme); nothing set = the
// app's look. A visual's own Look (Format tab) still wins over the theme for that one visual.
import { createContext } from 'react';
import ColorPicker, { NumberBox } from '../shared/ColorPicker.jsx';
import DashFont from './DashFont.jsx';
import { ShadowChoice } from './FormatPane.jsx';
import { fontCss } from './dashFonts.js';
import './format.css';

/** The series colours of this dashboard (null = the standard palette of Visual.jsx). */
export const PaletteContext = createContext(null);
/** The theme's text for the charts: { font, color, size } (null = the app's look). */
export const TextContext = createContext(null);

const SHADOWS = ['none', '0 1px 3px rgb(15 23 42 / .12)', '0 6px 16px rgb(15 23 42 / .16)', '0 14px 34px rgb(15 23 42 / .24)', '6px 6px 0 rgb(15 23 42 / .85)'];
const STANDARD = ['#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#e87ba4', '#008300', '#6250d6', '#e34948'];

/** The theme's text colour, unless it could not be read: dark text in the dark look (or light text in the light look) on
 *  visuals that keep the app's own background. Then the app's text colour is used there. */
function readableText(t, dark) {
  if (!t.text || t.tileBackground) return t.text;
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(t.text.slice(i, i + 2), 16));
  const light = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
  return (dark ? light < 0.4 : light > 0.75) ? undefined : t.text;
}

/** CSS variables on the dashboard for what the theme sets (analytics.css reads them only when present). */
export function themeStyle(theme = {}, dark = false) {
  const t = theme || {};
  const out = {};
  if (t.font && t.font !== 'theme') out['--dash-font'] = fontCss(t.font);
  if (t.titleSize) out['--dash-title-size'] = `${t.titleSize}px`;
  if (t.textSize) out['--dash-body-size'] = `${t.textSize}px`;
  const text = readableText(t, dark);
  if (text) out['--dash-text'] = text;
  if (t.tileBackground) out['--dash-tile-bg'] = t.tileBackground;
  if (t.radius != null) out['--dash-radius'] = `${t.radius}px`;
  if (t.shadow != null) out['--dash-shadow'] = SHADOWS[t.shadow];
  if (t.border === false) out['--dash-border'] = 'transparent';
  if (t.pageBackground) out['--dash-page-bg'] = t.pageBackground;
  if (t.paneBackground) out['--dash-pane-bg'] = t.paneBackground;
  if (t.cardBackground) out['--dash-card-bg'] = t.cardBackground;
  if (t.cardAccent) out['--dash-card-accent'] = t.cardAccent;
  return out;
}

export const paletteOf = (theme) => (theme?.palette === 'custom' && theme.colors?.length ? theme.colors : null);

export const textOf = (theme, dark = false) => (theme && ((theme.font && theme.font !== 'theme') || theme.text || theme.textSize)
  ? { font: theme.font && theme.font !== 'theme' ? fontCss(theme.font) : undefined, color: readableText(theme, dark), size: theme.textSize } : null);

function Color({ label, value, onChange }) {
  return (
    <div className="th-row"><span>{label}</span><ColorPicker wide label={label} auto="App look" value={value} onChange={onChange} /></div>
  );
}

const Row = ({ label, children }) => <div className="th-row"><span>{label}</span>{children}</div>;

function Group({ title, children, open }) {
  return <details className="viz-section th-group" open={open || undefined}><summary>{title}</summary>{children}</details>;
}

/** The Theme tab: settings for the whole dashboard. */
export function ThemeTab({ theme = {}, onChange }) {
  const t = theme || {};
  const put = (change) => {
    const next = { ...t, ...change };
    Object.keys(next).forEach((k) => (next[k] === undefined || next[k] === '' ? delete next[k] : null));
    onChange(next);
  };
  const colors = t.colors?.length ? t.colors : STANDARD;
  const custom = t.palette === 'custom';
  return (
    <div className="th">
      <p className="muted small">These settings are for the whole dashboard. A visual's own look (Format tab) still wins for that visual.</p>

      <Group title="Colours of the data" open>
        <div className="th-seg" role="radiogroup" aria-label="Series colours">
          <button type="button" role="radio" aria-checked={!custom} className={!custom ? 'on' : ''} onClick={() => put({ palette: undefined, colors: undefined })}>Standard</button>
          <button type="button" role="radio" aria-checked={custom} className={custom ? 'on' : ''} onClick={() => put({ palette: 'custom', colors })}>My colours</button>
        </div>
        {!custom && <div className="th-strip" aria-hidden="true">{colors.map((c) => <i key={c} style={{ background: c }} />)}</div>}
        {custom && (
          <div className="th-colors" aria-label="Series colours in order">
            {colors.map((c, i) => (
              <ColorPicker key={i} icon={i + 1} label={`Colour ${i + 1}`} auto="Standard" value={c}
                onChange={(v) => put({ palette: 'custom', colors: colors.map((x, j) => (j === i ? v || STANDARD[i] : x)) })} />
            ))}
          </div>
        )}
        <p className="muted small">{custom ? 'Series 1 gets colour 1, series 2 colour 2… Keep them clearly different.' : 'Standard colours stay apart for colour-blind readers too.'}</p>
      </Group>

      <Group title="Text" open>
        <Row label="Font"><DashFont value={t.font === 'theme' ? undefined : t.font} onChange={(v) => put({ font: v })} /></Row>
        <Row label="Title size"><NumberBox label="Title size" unit="px" min={8} max={72} start={13} value={t.titleSize} onChange={(v) => put({ titleSize: v })} /></Row>
        <Row label="Text size"><NumberBox label="Text size" unit="px" min={8} max={32} start={12} value={t.textSize} onChange={(v) => put({ textSize: v })} /></Row>
        <Color label="Text colour" value={t.text} onChange={(v) => put({ text: v })} />
      </Group>

      <Group title="Visuals">
        <Color label="Background" value={t.tileBackground} onChange={(v) => put({ tileBackground: v })} />
        <Row label="Round corners"><NumberBox label="Round corners" unit="px" min={0} max={28} start={10} value={t.radius} onChange={(v) => put({ radius: v })} /></Row>
        <ShadowChoice auto="App" label="Shadow of the visuals" value={t.shadow} onChange={(v) => put({ shadow: v })} />
        <label className="check"><input type="checkbox" checked={t.border !== false} onChange={(e) => put({ border: e.target.checked ? undefined : false })} /> Border around each visual</label>
      </Group>

      <Group title="Page">
        <Color label="Page background" value={t.pageBackground} onChange={(v) => put({ pageBackground: v })} />
        <Row label="Space between"><NumberBox label="Space between the visuals" unit="px" min={4} max={28} start={12} value={t.gap} onChange={(v) => put({ gap: v })} /></Row>
      </Group>

      <Group title="Filters pane">
        <Color label="Pane background" value={t.paneBackground} onChange={(v) => put({ paneBackground: v })} />
      </Group>

      <Group title="Filter cards">
        <Color label="Card background" value={t.cardBackground} onChange={(v) => put({ cardBackground: v })} />
        <Color label="Card accent (chosen)" value={t.cardAccent} onChange={(v) => put({ cardAccent: v })} />
      </Group>

      {Object.keys(t).length > 0 && <button type="button" className="link-btn" onClick={() => onChange({})}>Back to the app look</button>}
    </div>
  );
}
