// How one visual looks, as a ribbon: groups of buttons with pictures. The same groups are drawn in the Analytics
// ribbon's Format tab (a strip) and in the edit pane's Format tab (cards under each other).
import ColorPicker, { NumberBox } from '../shared/ColorPicker.jsx';
import DashFont from './DashFont.jsx';

const P = ({ d, size = 18 }) => <svg viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={d} /></svg>;
const ICON = {
  auto: 'M4 12a8 8 0 0 1 14-5l2 2M20 4v5h-5M20 12a8 8 0 0 1-14 5l-2-2M4 20v-5h5',
  big: 'M4 6h16M4 12h11M4 18h6', small: 'M4 6h6M4 12h11M4 18h16',
  az: 'M4 10l3-7 3 7M5 8h4M4 14h6l-6 7h6M17 4v16M14 17l3 3 3-3', za: 'M4 3h6l-6 7h6M4 21l3-7 3 7M5 19h4M17 4v16M14 17l3 3 3-3',
  stack: 'M5 21v-6h5v6zM5 15V8h5v7M14 21V11h5v10M14 11V4h5v7', labels: 'M5 20v-7h5v7zM14 20V10h5v10zM6 9h3M15 6h3',
  left: 'M4 6h16M4 11h10M4 16h16M4 21h10', center: 'M4 6h16M7 11h10M4 16h16M7 21h10', right: 'M4 6h16M10 11h10M4 16h16M10 21h10',
  border: 'M4 4h16v16H4zM12 4v16M4 12h16', turnL: 'M4 5v5h5M4 10a8 8 0 1 1 1 7', turnR: 'M20 5v5h-5M20 10a8 8 0 1 0-1 7',
  lock: 'M6 11h12v9H6zM9 11V7a3 3 0 0 1 6 0v4', phone: 'M8 3h8v18H8zM3 3l18 18', copy: 'M8 8h12v12H8zM4 16V4h12',
  trash: 'M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14M10 11v6M14 11v6', undo: 'M9 5L4 10l5 5M4 10h10a5 5 0 0 1 0 10h-3', redo: 'M15 5l5 5-5 5M20 10H10a5 5 0 0 0 0 10h3',
};
const Tool = ({ icon, text, label, on, onClick, danger, disabled, children }) => (
  <button type="button" className={`fmt-btn ${on ? 'on' : ''} ${danger ? 'danger' : ''}`} aria-pressed={on === undefined ? undefined : Boolean(on)} title={label} aria-label={label} onClick={() => onClick?.()} disabled={disabled}>
    {children || <P d={ICON[icon]} />}{text && <span>{text}</span>}
  </button>
);
const Group = ({ label, children }) => (
  <div className="fmt-group" role="group" aria-label={label}><div className="fmt-items">{children}</div><div className="fmt-label">{label}</div></div>
);

const FORMATS = [['', '123', 'Automatic'], ['integer', '1,234', 'Whole numbers'], ['compact', '1.2M', 'Short: 1.2M, 3.4K'], ['percent', '%', 'Percent: 0.25 shows as 25%']];
const ORDERS = [['', 'auto', 'Auto', 'Automatic order'], ['value:0|desc', 'big', 'Biggest', 'Biggest value first'], ['value:0|asc', 'small', 'Smallest', 'Smallest value first'],
  ['group:0|asc', 'az', 'A to Z', 'A to Z, oldest first'], ['group:0|desc', 'za', 'Z to A', 'Z to A, newest first']];
const SHADOWS = [['', 'Theme'], ['0', 'None'], ['1', 'Soft'], ['2', 'Medium'], ['3', 'Strong'], ['4', 'Hard']];

/** Six little pictures of a shadow; '' = the look that counts otherwise. */
export function ShadowChoice({ value, onChange, auto = 'Theme', label = 'Shadow' }) {
  return (
    <div className="fmt-shadows" role="radiogroup" aria-label={label}>
      {SHADOWS.map(([id, name]) => {
        const on = String(value ?? '') === id;
        return (
          <button key={id} type="button" role="radio" aria-checked={on} className={`fmt-shadow ${on ? 'on' : ''}`} onClick={() => onChange(id === '' ? undefined : Number(id))}>
            <i className={`s${id || 't'}`} /><span>{id === '' ? auto : name}</span>
          </button>
        );
      })}
    </div>
  );
}

/** place: 'ribbon' | 'pane'. onUndo / onRedo: undefined when there is nothing to take back. */
export default function FormatPane({ tile, onChange, onRemove, onDuplicate, onUndo, onRedo, place = 'pane' }) {
  const style = tile.options?.style || {};
  const set = (change) => onChange({ ...tile, ...change });
  const option = (change) => set({ options: { ...tile.options, ...change } });
  const put = (change) => {
    const next = { ...style, ...change };
    Object.keys(next).forEach((k) => { if (next[k] === undefined || next[k] === '') delete next[k]; });
    option({ style: next });
  };
  const sort = tile.sort?.[0] ? `${tile.sort[0].by}|${tile.sort[0].dir}` : '';
  const turn = (by) => { const next = (((style.rotate || 0) + by + 540) % 360) - 180; put({ rotate: next || undefined }); };
  const series = ['column', 'bar', 'line', 'area'].includes(tile.type);
  const bold = style.titleBold !== false;
  return (
    <div className={`fmt ${place}`}>
      <Group label="Visual">
        <Tool icon="undo" text="Undo" label="Undo (Ctrl+Z)" onClick={onUndo} disabled={!onUndo} />
        <Tool icon="redo" text="Redo" label="Redo (Ctrl+Y)" onClick={onRedo} disabled={!onRedo} />
        <Tool icon="copy" text="Copy" label="Make a copy of this visual (Ctrl+D)" onClick={onDuplicate} />
        <Tool icon="trash" text="Delete" label="Delete this visual. Ctrl+Z brings it back" danger onClick={onRemove} />
      </Group>

      <Group label="Title">
        {place === 'pane' && <input className="fmt-title" value={tile.title} maxLength={120} placeholder="Title of the visual" aria-label="Title" onChange={(e) => set({ title: e.target.value })} />}
        <div className="fmt-row">
          <DashFont value={style.titleFont} auto="Theme font" label="Title font" onChange={(v) => put({ titleFont: v })} />
          <NumberBox label="Title size" min={8} max={72} start={13} value={style.titleSize} onChange={(v) => put({ titleSize: v })} />
        </div>
        <div className="fmt-row">
          <Tool label="Bold" on={bold} onClick={() => put({ titleBold: bold ? false : undefined })}><b>B</b></Tool>
          <Tool label="Italic" on={Boolean(style.titleItalic)} onClick={() => put({ titleItalic: style.titleItalic ? undefined : true })}><i className="fmt-it">I</i></Tool>
          <ColorPicker label="Title colour" icon="A" auto="Theme colour" value={style.titleColor} onChange={(v) => put({ titleColor: v })} />
          <span className="fmt-sep" />
          {['left', 'center', 'right'].map((side) => (
            <Tool key={side} icon={side} label={side === 'center' ? 'Title in the middle' : `Title on the ${side}`} on={(style.titleAlign || 'left') === side} onClick={() => put({ titleAlign: side === 'left' ? undefined : side })} />
          ))}
        </div>
      </Group>

      {tile.type !== 'slicer' && (
        <Group label="Numbers">
          {FORMATS.map(([id, text, label]) => <Tool key={id} label={label} on={(tile.options?.format || '') === id} onClick={() => option({ format: id })}><b className="fmt-num">{text}</b></Tool>)}
        </Group>
      )}

      {(series || tile.type === 'table') && (
        <Group label="Order">
          {ORDERS.map(([id, icon, text, label]) => (
            <Tool key={id} icon={icon} text={text} label={label} on={sort === id} onClick={() => { const [by, dir] = id.split('|'); set({ sort: id ? [{ by, dir }] : [] }); }} />
          ))}
        </Group>
      )}

      {!['kpi', 'slicer', 'ml'].includes(tile.type) && (
        <Group label={series ? 'Labels and rows' : 'Rows'}>
          {series && <Tool icon="stack" text="Stack" label="Put the series on top of each other" on={Boolean(tile.options?.stacked)} onClick={() => option({ stacked: !tile.options?.stacked })} />}
          {series && <Tool icon="labels" text="Values" label="Write the value on each bar or point" on={Boolean(tile.options?.labels)} onClick={() => option({ labels: !tile.options?.labels })} />}
          <div className="fmt-field"><span>Show at most</span><NumberBox label="Show at most (rows or categories)" placeholder="All" min={1} max={5000} start={10} value={tile.limit || undefined} onChange={(v) => set({ limit: v || null })} /></div>
        </Group>
      )}

      <Group label="Fill and border">
        <div className="fmt-field"><span>Background</span><ColorPicker wide label="Background" auto="Theme" none="No fill" value={style.background} onChange={(v) => put({ background: v })} /></div>
        <div className="fmt-field"><span>Corners</span><NumberBox label="Round corners" min={0} max={28} start={10} unit="px" value={style.radius} onChange={(v) => put({ radius: v })} /></div>
        <Tool icon="border" text="Border" label="A line around the visual" on={style.border !== false} onClick={() => put({ border: style.border === false ? undefined : false })} />
      </Group>

      <Group label="Shadow">
        <ShadowChoice value={style.shadow} onChange={(v) => put(v === undefined ? { shadow: undefined, shadowColor: undefined } : { shadow: v })} />
        {style.shadow > 0 && <div className="fmt-field"><span>Colour</span><ColorPicker wide label="Shadow colour" auto="Automatic" value={style.shadowColor} onChange={(v) => put({ shadowColor: v })} /></div>}
      </Group>

      <Group label="Turn and place">
        <div className="fmt-row">
          <Tool icon="turnL" label="Turn left 90°" onClick={() => turn(-90)} />
          <NumberBox label="Turn (degrees)" placeholder="0" min={-180} max={180} step={5} start={0} unit="°" value={style.rotate} onChange={(v) => put({ rotate: v || undefined })} />
          <Tool icon="turnR" label="Turn right 90°" onClick={() => turn(90)} />
        </div>
        <div className="fmt-row">
          <Tool icon="lock" text="Lock" label="Lock place and size: cannot be dragged" on={Boolean(style.locked)} onClick={() => put({ locked: style.locked ? undefined : true })} />
          <Tool icon="phone" text="Not on phones" label="Hide this visual on phones" on={Boolean(style.hideOnPhone)} onClick={() => put({ hideOnPhone: style.hideOnPhone ? undefined : true })} />
        </div>
      </Group>

      {Object.keys(style).length > 0 && <Group label="Look"><Tool icon="auto" text="Back to the theme" label="Take this visual's own look away" onClick={() => option({ style: {} })} /></Group>}
    </div>
  );
}
