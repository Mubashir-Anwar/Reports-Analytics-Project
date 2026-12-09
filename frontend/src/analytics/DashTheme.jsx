// A dashboard's own theme (edit → Theme tab): the colours of the series, the text, the visuals, the page, the
// Filters pane and its cards. Saved with the dashboard (backend analytics/store.py clean_theme); nothing set = the
// app's look. A visual's own Look (Format tab) still wins over the theme for that one visual.
import { createContext } from 'react';

/** The series colours of this dashboard (null = the standard palette of Visual.jsx). */
export const PaletteContext = createContext(null);

const FONTS = {
  sans: 'ui-sans-serif, system-ui, "Segoe UI", Roboto, Arial, sans-serif',
  serif: 'Georgia, "Times New Roman", serif',
  mono: 'ui-monospace, Consolas, "Cascadia Code", monospace',
  rounded: '"Nunito", "Segoe UI Rounded", ui-rounded, system-ui, sans-serif',
};
const SHADOWS = ['none', '0 1px 3px rgb(15 23 42 / .12)', '0 6px 16px rgb(15 23 42 / .16)', '0 14px 34px rgb(15 23 42 / .24)', '6px 6px 0 rgb(15 23 42 / .85)'];
const STANDARD = ['#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#e87ba4', '#008300', '#6250d6', '#e34948'];

/** CSS variables on the dashboard for what the theme sets (analytics.css reads them only when present). */
export function themeStyle(theme = {}) {
  const t = theme || {};
  const out = {};
  if (t.font && t.font !== 'theme') out['--dash-font'] = FONTS[t.font];
  if (t.titleSize) out['--dash-title-size'] = `${t.titleSize}px`;
  if (t.text) out['--dash-text'] = t.text;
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

function Color({ label, value, onChange }) {
  return (
    <label className="look-row"><span>{label}</span>
      <input type="color" value={value || '#ffffff'} onChange={(e) => onChange(e.target.value)} aria-label={label} />
      {value ? <button type="button" className="link-btn" onClick={() => onChange(undefined)}>App look</button> : <output className="muted">App look</output>}
    </label>
  );
}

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
        <div className="seg" role="radiogroup" aria-label="Series colours">
          <button type="button" role="radio" aria-checked={!custom} className={!custom ? 'on' : ''} onClick={() => put({ palette: undefined, colors: undefined })}>Standard</button>
          <button type="button" role="radio" aria-checked={custom} className={custom ? 'on' : ''} onClick={() => put({ palette: 'custom', colors })}>My colours</button>
        </div>
        <div className="th-swatches" aria-label="Series colours in order">
          {colors.map((c, i) => (
            <label key={i} className="th-swatch" title={`Series ${i + 1}`}>
              <input type="color" value={c} disabled={!custom} aria-label={`Series ${i + 1} colour`}
                onChange={(e) => put({ palette: 'custom', colors: colors.map((x, j) => (j === i ? e.target.value : x)) })} />
            </label>
          ))}
        </div>
        <p className="muted small">The first series always gets the first colour, the second the second… Standard colours are checked to stay apart for colour-blind readers; with your own colours, keep them clearly different.</p>
      </Group>

      <Group title="Text">
        <label className="field"><span>Font</span>
          <select value={t.font || 'theme'} onChange={(e) => put({ font: e.target.value === 'theme' ? undefined : e.target.value })}>
            <option value="theme">App look</option><option value="sans">Sans</option><option value="serif">Serif</option><option value="mono">Monospace</option><option value="rounded">Rounded</option>
          </select>
        </label>
        <label className="look-row"><span>Title size</span>
          <input type="range" min="11" max="28" value={t.titleSize || 13} onChange={(e) => put({ titleSize: Number(e.target.value) })} aria-label="Visual title size" />
          <output>{t.titleSize ? `${t.titleSize}px` : 'App look'}</output>
        </label>
        <Color label="Text colour" value={t.text} onChange={(v) => put({ text: v })} />
      </Group>

      <Group title="Visuals">
        <Color label="Background" value={t.tileBackground} onChange={(v) => put({ tileBackground: v })} />
        <label className="look-row"><span>Corners</span>
          <input type="range" min="0" max="28" value={t.radius ?? 10} onChange={(e) => put({ radius: Number(e.target.value) })} aria-label="Corner radius of the visuals" />
          <output>{t.radius == null ? 'App look' : `${t.radius}px`}</output>
        </label>
        <label className="field"><span>Shadow</span>
          <select value={t.shadow ?? ''} onChange={(e) => put({ shadow: e.target.value === '' ? undefined : Number(e.target.value) })}>
            <option value="">App look</option><option value="0">None</option><option value="1">Soft</option><option value="2">Medium</option><option value="3">Deep</option><option value="4">Hard block</option>
          </select>
        </label>
        <label className="check"><input type="checkbox" checked={t.border !== false} onChange={(e) => put({ border: e.target.checked ? undefined : false })} /> Border around each visual</label>
      </Group>

      <Group title="Page">
        <Color label="Page background" value={t.pageBackground} onChange={(v) => put({ pageBackground: v })} />
        <label className="look-row"><span>Space between</span>
          <input type="range" min="4" max="28" value={t.gap || 12} onChange={(e) => put({ gap: Number(e.target.value) })} aria-label="Space between the visuals" />
          <output>{t.gap ? `${t.gap}px` : 'App look'}</output>
        </label>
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
