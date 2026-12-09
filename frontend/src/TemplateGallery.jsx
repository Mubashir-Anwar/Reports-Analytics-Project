// "Choose a layout" (like a classic report designer's report templates). Nothing changes until one is chosen.
// Groups (Start, Letters, Business, People), My layouts and Team layouts; a search; every card shows a small page drawn
// from the layout's real design and turns in 3D under the mouse; the chosen one is shown big on the right.
// Keyboard: arrows move, Enter uses, / searches, Esc closes. "Save this design as a layout" keeps the current design
// (no data, no query, no adapter) as My layout, for me only or for the whole team.
// The Table report asks how it should look first (title place, headings, borders, column widths, Excel), with a
// small live preview; the answers are remembered for the next table.
import { useEffect, useMemo, useRef, useState } from 'react';
import { ROLES, TEMPLATES, TEMPLATE_GROUPS, applyTemplate, guessRoles } from './templates.js';
import { TABLE_OPTIONS } from './designModel.js';
import { api } from './api.js';
import './layout-gallery.css';

const REMEMBER = 'designer.tableOptions';
/** Layouts people usually already have on paper: ask for their own design before the ready-made one. */
const OWN_DESIGN = { letter: 'letter', offer: 'letter', certificate: 'certificate', form: 'form', invoice: 'invoice', challan: 'challan', idcard: 'card' };

function rememberedOptions() {
  try { return { ...TABLE_OPTIONS, ...JSON.parse(window.localStorage.getItem(REMEMBER) || '{}') }; } catch { return { ...TABLE_OPTIONS }; }
}

/** A small drawing of a real design: every element as a box, bands stacked like on paper (detail three times). */
const SECTION_ORDER = ['title', 'pageHeader', 'columnHeader'];
const SECTION_END = ['columnFooter', 'summary'];
function bandsOf(band) { return band ? [band, ...(band.more || [])] : []; }
export function MiniPage({ design, className = '' }) {
  const page = design?.page || { width: 595, height: 842, margins: { top: 30, left: 30, right: 30, bottom: 30 } };
  const m = page.margins || { top: 0, left: 0, right: 0, bottom: 0 };
  const b = design?.bands || {};
  const flow = [];
  const add = (band) => bandsOf(band).forEach((x) => { if (x && x.height) flow.push(x); });
  SECTION_ORDER.forEach((key) => add(b[key]));
  Object.values(b.groupHeaders || {}).forEach(add);
  const detail = bandsOf(b.detail).filter((x) => x && x.height);
  const repeat = detail.length && detail.reduce((sum, x) => sum + x.height, 0) < 120 ? 4 : 1;
  for (let i = 0; i < repeat; i += 1) detail.forEach((x) => flow.push(x));
  Object.values(b.groupFooters || {}).forEach(add);
  SECTION_END.forEach((key) => add(b[key]));
  const placed = [];
  let y = m.top;
  for (const band of flow) { placed.push([band, y]); y += band.height; }
  const footer = bandsOf(b.pageFooter).filter((x) => x && x.height);
  let fy = page.height - m.bottom - footer.reduce((sum, x) => sum + x.height, 0);
  footer.forEach((band) => { placed.push([band, fy]); fy += band.height; });
  if (b.background?.elements?.length) placed.unshift([b.background, m.top]);
  const shape = (el, top, key) => {
    const x = m.left + (el.x || 0); const yy = top + (el.y || 0); const w = Math.max(1, el.width || 0); const h = Math.max(1, el.height || 0);
    if (yy > page.height) return null;
    switch (el.type) {
      case 'line': return <rect key={key} x={x} y={yy} width={w} height={Math.max(1.2, el.borderWidth || 1)} fill={el.borderColor || '#334155'} />;
      case 'rectangle': case 'frame': case 'ellipse':
        return <rect key={key} x={x} y={yy} width={w} height={h} rx={el.type === 'ellipse' ? h / 2 : 1} fill={el.backColor || 'none'} stroke={el.borderWidth ? (el.borderColor || '#94a3b8') : 'none'} strokeWidth={Math.max(1, el.borderWidth || 0)} />;
      case 'image': return <rect key={key} x={x} y={yy} width={w} height={h} rx="2" fill="#bfdbfe" />;
      case 'chart': return <g key={key}>{[0.5, 0.8, 0.35, 0.65, 0.9, 0.45].map((v, i) => <rect key={i} x={x + (i * w) / 6 + 4} y={yy + h * (1 - v)} width={w / 6 - 8} height={h * v} fill="#3355ff" opacity={0.25 + v * 0.6} />)}</g>;
      case 'barcode': return <rect key={key} x={x} y={yy} width={w} height={h} fill="#0f172a" opacity=".75" />;
      case 'break': return null;
      case 'staticText': case 'textField': {
        const size = Math.min(h, Math.max(4, (el.fontSize || 10) * 0.7));
        const dark = el.bold || (el.fontSize || 10) >= 13;
        const ink = el.color && el.color !== '#000000' ? el.color : (dark ? '#1e293b' : '#94a3b8');
        const bar = el.align === 'center' ? [x + w * 0.2, w * 0.6] : el.align === 'right' ? [x + w * 0.35, w * 0.65] : [x, w * (el.type === 'textField' ? 0.75 : 0.6)];
        const lines = h > size * 3 ? Math.min(8, Math.floor(h / (size * 1.8))) : 1;
        return (
          <g key={key}>
            {el.backColor && <rect x={x} y={yy} width={w} height={h} fill={el.backColor} />}
            {Array.from({ length: lines }, (_, i) => <rect key={i} x={bar[0]} y={yy + (h - size) / (lines > 1 ? h : 2) + i * size * 1.8} width={i === lines - 1 && lines > 1 ? bar[1] * 0.6 : bar[1]} height={size * 0.8} rx={size * 0.2} fill={ink} />)}
          </g>
        );
      }
      default: return <rect key={key} x={x} y={yy} width={w} height={h} fill="#e2e8f0" />;
    }
  };
  return (
    <svg viewBox={`0 0 ${page.width} ${page.height}`} className={`mini-page ${className}`} aria-hidden="true" preserveAspectRatio="xMidYMid meet">
      <rect x="0" y="0" width={page.width} height={page.height} fill="#ffffff" />
      {placed.map(([band, top], i) => (band.elements || []).map((el, j) => shape(el, top, `${i}-${j}`)))}
    </svg>
  );
}

const pageOf = (id, columns, title) => {
  // no fields yet: placeholder columns (no made-up data), so the Table picture has something to draw
  const sample = columns.length ? columns : (id === 'table' ? ['Field 1', 'Field 2', 'Field 3', 'Field 4'] : []);
  try { return TEMPLATES.find((t) => t.id === id).build(sample, title, { fieldFormats: {}, variables: [], calculatedFields: [], functions: [], sort: [], groups: [], bands: {} }, { ...TABLE_OPTIONS }); } catch { return null; }
};

/** One question with a few answers as buttons. */
function Choice({ label, value, options, onChange, hint }) {
  return (
    <div className="to-choice">
      <span className="to-label">{label}</span>
      <div className="to-buttons" role="radiogroup" aria-label={label}>
        {options.map(([v, text]) => (
          <button key={String(v)} type="button" role="radio" aria-checked={value === v} className={value === v ? 'on' : ''} onClick={() => onChange(v)}>{text}</button>
        ))}
      </div>
      {hint && <small className="muted">{hint}</small>}
    </div>
  );
}

const YES_NO = [[true, 'Yes'], [false, 'No']];
const FILLS = [['#e2e8f0', 'Grey'], ['#bfdbfe', 'Blue'], ['#dcfce7', 'Green'], ['', 'None']];

/** A small picture of the table with the chosen options (the first columns, three sample rows). */
function TablePreview({ o, columns, title, reportId }) {
  const cols = (columns.length ? columns : ['Field 1', 'Field 2', 'Field 3']).slice(0, 5);
  const head = { textAlign: o.headAlign, verticalAlign: o.headVAlign, fontWeight: o.headBold ? 700 : 400, background: o.headFill || 'transparent', border: o.headBorder ? '1px solid #64748b' : '1px solid transparent', height: 26 };
  const cell = { border: o.dataBorder ? '1px solid #64748b' : '1px solid transparent' };
  return (
    <div className="to-preview" aria-label="Preview">
      <div className="to-top">
        {o.showTitle && <b className="to-title" style={{ textAlign: o.titleAlign }}>{title || 'Report'}</b>}
        {o.infoBox && (
          <table className="to-info"><tbody>
            <tr><th>Report ID:</th><td>{reportId || 'REPORT_ID'}</td></tr>
            <tr><th>Run on:</th><td>19-Nov-2026 13:19</td></tr>
            <tr><th>Page:</th><td>1 of 3</td></tr>
          </tbody></table>
        )}
      </div>
      <table className="to-table" style={o.widths === 'equal' ? { width: '100%', tableLayout: 'fixed' } : undefined}>
        <thead><tr>{cols.map((c) => <th key={c} style={head}>{c}</th>)}{columns.length > 5 && <th style={head}>…</th>}</tr></thead>
        <tbody>{[1, 2, 3].map((r) => <tr key={r}>{cols.map((c) => <td key={c} style={cell}>{`${c.split('.').pop()} ${r}`}</td>)}{columns.length > 5 && <td style={cell}>…</td>}</tr>)}</tbody>
      </table>
      <div className="to-bottom">
        {o.totalRecords ? <small><b>Total records: 3</b></small> : <span />}
        {o.pageNumbers && <small>Page 1 of 3</small>}
      </div>
    </div>
  );
}

/** Save the current design as a layout: a name, a few words, and who sees it. */
function SaveLayout({ design, title, onClose, onSaved }) {
  const [name, setName] = useState(title && title !== 'New report' ? `${title} layout` : '');
  const [description, setDescription] = useState('');
  const [team, setTeam] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const save = async (event) => {
    event.preventDefault();
    setBusy(true); setProblem('');
    try {
      const { layout } = await api.saveLayout({ name, description, team, design });
      onSaved({ ...layout, design });
    } catch (error) { setProblem(error.message); } finally { setBusy(false); }
  };
  return (
    <div className="modal-back lg-save" onMouseDown={(e) => e.target === e.currentTarget && onClose()} onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); onClose(); } }}>
      <form className="modal" role="dialog" aria-modal="true" aria-label="Save as a layout" onSubmit={save}>
        <h3>Save this design as a layout</h3>
        <p className="muted">The page, bands, elements, styles, variables and groups are kept. The data, the query and the data adapter are not: each report that uses the layout keeps its own.</p>
        <div className="lg-save-body">
          <span className="lg-paper big"><MiniPage design={design} /></span>
          <div className="lg-save-form">
            <label>Name<input value={name} onChange={(e) => setName(e.target.value)} maxLength={80} required autoFocus /></label>
            <label>A few words <small className="muted">(optional)</small><input value={description} onChange={(e) => setDescription(e.target.value)} maxLength={300} placeholder="e.g. Branch offer letter with yellow highlights" /></label>
            <fieldset className="lg-who"><legend>Who can use it</legend>
              <label><input type="radio" name="lg-who" checked={!team} onChange={() => setTeam(false)} /> <b>Only me</b><small>It is listed under My layouts.</small></label>
              <label><input type="radio" name="lg-who" checked={team} onChange={() => setTeam(true)} /> <b>Everyone in the team</b><small>Every Designer user sees it under Team layouts; only you can change or delete it.</small></label>
            </fieldset>
          </div>
        </div>
        {problem && <p className="err" role="alert">{problem}</p>}
        <div className="row">
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button type="submit" className="btn primary" disabled={busy || !name.trim()}>{busy ? 'Saving…' : 'Save layout'}</button>
        </div>
      </form>
    </div>
  );
}

export default function TemplateGallery({ report, design, onApply, onClose, onImportDesign, startSaving = false }) {
  const [chosen, setChosen] = useState('letter');
  const [group, setGroup] = useState('All');
  const [search, setSearch] = useState('');
  const [chosenKey, setChosenKey] = useState('t:letter');
  const [mine, setMine] = useState([]);
  const [shared, setShared] = useState([]);
  const [designs, setDesigns] = useState({});          // my / team layouts' designs, read when chosen
  const [saving, setSaving] = useState(startSaving);
  const [problem, setProblem] = useState('');
  const searchBox = useRef(null);
  const grid = useRef(null);
  useEffect(() => {
    // a layout saved before this list arrives (a slow server) stays in it
    api.layouts().then((r) => {
      const listed = r.mine || [];
      setMine((saved) => [...listed, ...saved.filter((item) => !listed.some((l) => l.id === item.id))]);
      setShared(r.shared || []);
    }).catch(() => { /* no Designer right or offline: built-in layouts only */ });
  }, []);
  const builtIn = useMemo(() => TEMPLATES.map((t) => ({ key: `t:${t.id}`, id: t.id, name: t.name, text: t.text, design: pageOf(t.id, report.columns, report.title),
    group: (TEMPLATE_GROUPS.find(([, ids]) => ids.includes(t.id)) || ['Start'])[0] })), [report.columns, report.title]);
  const own = (list, groupName) => list.map((l) => ({ key: `my:${l.id}`, layoutId: l.id, name: l.name, text: l.description || `${l.page?.elements ?? 0} elements · ${l.page?.width}×${l.page?.height}`,
    owner: l.owner, mine: l.mine, team: l.team, group: groupName, design: l.design || designs[l.id] || null }));
  const all = [...builtIn, ...own(mine, 'My layouts'), ...own(shared, 'Team layouts')];
  const groups = [['All', builtIn.length], ...TEMPLATE_GROUPS.map(([name, ids]) => [name, ids.length]), ['My layouts', mine.length], ['Team layouts', shared.length]];
  const words = search.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const cards = all.filter((c) => (group === 'All' ? c.group !== 'My layouts' && c.group !== 'Team layouts' || words.length : c.group === group)
    && words.every((w) => `${c.name} ${c.text} ${c.group}`.toLowerCase().includes(w)));
  const chosenCard = all.find((c) => c.key === chosenKey) || cards[0] || null;
  useEffect(() => {   // a saved layout's design is read when it is chosen (the list carries only names)
    const card = all.find((c) => c.key === chosenKey);
    if (!card?.layoutId || designs[card.layoutId]) return;
    api.layout(card.layoutId).then((r) => setDesigns((d) => ({ ...d, [card.layoutId]: r.layout.design }))).catch((e) => setProblem(e.message));
  }, [chosenKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const choose = (card) => { setChosenKey(card.key); if (card.id) setChosen(card.id); setProblem(''); };
  const use = async (card) => {
    if (!card) return;
    if (card.id) { apply(card.id); return; }
    let picked = designs[card.layoutId] || card.design;
    try {
      if (!picked) { picked = (await api.layout(card.layoutId)).layout.design; }
    } catch (error) { setProblem(error.message); return; }
    if (hasContent && !window.confirm(`Replace the current design with “${card.name}”? (Ctrl+Z undoes it)`)) return;
    onApply({ ...design, ...picked, bands: { groupHeaders: {}, groupFooters: {}, ...picked.bands },
      datasets: [...(design.datasets || []), ...(picked.datasets || []).filter((d) => !(design.datasets || []).some((x) => x.name === d.name))] }, card.name);
  };
  const share = async (card) => {
    try {
      const { layout } = await api.updateLayout(card.layoutId, { team: !card.team });
      setMine((list) => list.map((l) => (l.id === layout.id ? { ...l, ...layout } : l)));
    } catch (error) { setProblem(error.message); }
  };
  const remove = async (card) => {
    if (!window.confirm(`Delete the layout “${card.name}”? Reports made from it keep their design.`)) return;
    try {
      await api.deleteLayout(card.layoutId);
      setMine((list) => list.filter((l) => l.id !== card.layoutId));
      setChosenKey('t:letter'); setChosen('letter');
    } catch (error) { setProblem(error.message); }
  };
  const keys = (event) => {
    if (saving) return;
    if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); onClose(); return; }
    if (step !== 'pick' || event.ctrlKey || event.metaKey || event.altKey) return;   // the other steps: only Esc
    if (event.key === '/' && event.target.tagName !== 'INPUT') { event.preventDefault(); searchBox.current?.focus(); return; }
    const at = cards.findIndex((c) => c.key === chosenCard?.key);
    const across = Math.max(1, Math.round((grid.current?.clientWidth || 600) / 190));
    const move = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: across, ArrowUp: -across }[event.key];
    if (move && (event.target.tagName !== 'INPUT' || event.key.startsWith('ArrowD') || event.key.startsWith('ArrowU'))) {
      event.preventDefault();
      const next = cards[Math.min(cards.length - 1, Math.max(0, (at < 0 ? 0 : at) + move))];
      if (next) { choose(next); grid.current?.querySelector(`[data-key="${CSS.escape(next.key)}"]`)?.focus(); }
    }
    if (event.key === 'Enter' && event.target.tagName !== 'BUTTON' && chosenCard) { event.preventDefault(); use(chosenCard); }
  };
  const [step, setStep] = useState('pick');            // 'pick' → (Table report) 'options' | (Letter…) 'own'
  // The shortcuts shown at the bottom (← → choose, Enter use, / search, Esc close) work wherever the focus is: the
  // page behind still has it when the gallery opens, so they listen on the window, not only on the dialog.
  const keysRef = useRef(null);
  keysRef.current = keys;
  useEffect(() => {
    const listen = (event) => {
      if (event.defaultPrevented) return;
      const inside = event.target instanceof Element && event.target.closest('.template-modal, .lg-save');
      if (inside && event.key !== 'Escape' && step !== 'pick') return;    // typing in the options of a layout
      keysRef.current?.(event);
    };
    window.addEventListener('keydown', listen, true);
    return () => window.removeEventListener('keydown', listen, true);
  }, [step]);
  const [options, setOptions] = useState(rememberedOptions);
  const [roles, setRoles] = useState({});             // Invoice / Statement: which field is the invoice number, amount…
  const template = TEMPLATES.find((t) => t.id === chosen);
  const hasContent = Object.values(design.bands).some((band) => band?.elements?.length || band?.more?.length)
    || Object.values(design.bands.groupHeaders || {}).some((b) => b.elements.length);
  const missingFields = Boolean(chosenCard?.id) && template.needsFields && !report.columns.length;
  const nextLabel = !chosenCard ? 'Use' : !chosenCard.id ? `Use “${chosenCard.name}”`
    : template.hasOptions ? `Next: options for “${template.name}” →` : template.hasRoles && report.columns.length ? 'Next: choose the fields →'
      : OWN_DESIGN[chosen] && onImportDesign ? `Next: “${template.name}” →` : `Use “${template.name}”`;
  const set = (patch) => setOptions((o) => ({ ...o, ...patch }));

  const apply = (id = chosen, fromOptions = false) => {
    const picked = TEMPLATES.find((t) => t.id === id);
    if (picked.needsFields && !report.columns.length) return;
    if (picked.hasOptions && !fromOptions) { setChosen(id); setStep('options'); return; }  // ask how it should look first
    if (picked.hasRoles && report.columns.length && !fromOptions) { setChosen(id); setRoles(guessRoles(id, report.columns)); setStep('roles'); return; }
    if (OWN_DESIGN[id] && onImportDesign && !fromOptions) { setChosen(id); setStep('own'); return; }  // their own design first?
    if (hasContent && !window.confirm('Replace the current design with this template? (Ctrl+Z undoes it)')) return;
    if (picked.hasOptions) {
      try { window.localStorage.setItem(REMEMBER, JSON.stringify(options)); } catch { /* not kept: fine */ }
    }
    onApply(applyTemplate(id, report.columns, report.title, design, { ...options, reportId: report.id, ...(picked.hasRoles ? { roles } : {}) }), picked.name);
  };

  if (step === 'roles') {
    const list = ROLES[chosen];
    const missing = list.filter(([key]) => !roles[key]);
    return (
      <div className="modal-back" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
        <div className="modal template-modal" role="dialog" aria-label={`${template.name}: which field is which`}>
          <h3>{template.name} — which field is which?</h3>
          <p className="muted">Guessed from the field names; change any that are wrong. Leave one empty and a placeholder is put there for you to change later.</p>
          <div className="role-grid">
            {list.map(([key, label, , hint]) => (
              <label key={key} className="role-row">
                <span><b>{label}</b>{hint && <small>{hint}</small>}</span>
                <select value={roles[key] || ''} onChange={(e) => setRoles((r) => ({ ...r, [key]: e.target.value }))}>
                  <option value="">— none (placeholder) —</option>
                  {report.columns.map((c) => <option key={c} value={c}>{c}</option>)}
                </select>
              </label>
            ))}
          </div>
          {missing.length > 0 && <p className="muted small">Not chosen: {missing.map(([, label]) => label).join(', ')}.</p>}
          <div className="row">
            <button className="btn" onClick={() => setStep('pick')}>← Other layouts</button>
            <button className="btn" onClick={onClose}>Cancel</button>
            <button className="btn primary" onClick={() => apply(chosen, true)}>Create the {template.name.toLowerCase()}</button>
          </div>
        </div>
      </div>
    );
  }

  if (step === 'own') {
    const what = OWN_DESIGN[chosen];
    return (
      <div className="modal-back" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
        <div className="modal template-modal own-design" role="dialog" aria-label={`Your own ${what} design`}>
          <h3>Do you already have a design for this {what}?</h3>
          <p className="muted">If your {what} already exists — as a PDF, Word file, Illustrator file, or even a scan or photo — it can be rebuilt here exactly as it looks. Then you choose which texts are filled from the data (name, date, amount…).</p>
          <div className="own-choices">
            <button type="button" className="own-card primary" onClick={() => onImportDesign(what)}>
              <b>Yes — use my own design</b>
              <span>PDF · Word .docx · Illustrator .ai · PNG / JPEG scan. The text of a scan or photo is read with OCR.</span>
            </button>
            <button type="button" className="own-card" onClick={() => apply(chosen, true)}>
              <span className="lg-paper"><MiniPage design={pageOf(chosen, report.columns, report.title)} /></span>
              <b>No — start from the ready-made {template.name}</b>
              <span>{template.text}</span>
            </button>
          </div>
          <div className="row">
            <button className="btn" onClick={() => setStep('pick')}>← Other layouts</button>
            <button className="btn" onClick={onClose}>Cancel</button>
          </div>
        </div>
      </div>
    );
  }

  if (step === 'options') {
    return (
      <div className="modal-back" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
        <div className="modal template-modal table-options" role="dialog" aria-label="Table report options">
          <h3>Table report — how should it look?</h3>
          <p className="muted">{report.columns.length} fields from the query become the columns. Pick what you want; the preview changes at once. Everything can still be changed on the canvas later.</p>
          <div className="to-body">
            <div className="to-form">
              <fieldset>
                <legend>Top of the report</legend>
                <Choice label="Report name" value={options.showTitle} options={YES_NO} onChange={(v) => set({ showTitle: v })} />
                {options.showTitle && <Choice label="Name position" value={options.titleAlign} options={[['left', 'Left'], ['center', 'Centre'], ['right', 'Right']]} onChange={(v) => set({ titleAlign: v })} />}
                <Choice label="Info box (right)" value={options.infoBox} options={YES_NO} onChange={(v) => set({ infoBox: v })} hint="Report ID, run date and Page X of Y in a bordered box." />
              </fieldset>
              <fieldset>
                <legend>Column headings</legend>
                <Choice label="Across" value={options.headAlign} options={[['left', 'Left'], ['center', 'Centre'], ['right', 'Right']]} onChange={(v) => set({ headAlign: v })} />
                <Choice label="Up / down" value={options.headVAlign} options={[['top', 'Top'], ['middle', 'Middle'], ['bottom', 'Bottom']]} onChange={(v) => set({ headVAlign: v })} />
                <Choice label="Bold" value={options.headBold} options={YES_NO} onChange={(v) => set({ headBold: v })} />
                <Choice label="Background" value={options.headFill} options={FILLS} onChange={(v) => set({ headFill: v })} />
              </fieldset>
              <fieldset>
                <legend>Borders and widths</legend>
                <Choice label="Border on every heading" value={options.headBorder} options={YES_NO} onChange={(v) => set({ headBorder: v })} />
                <Choice label="Border on every data cell" value={options.dataBorder} options={YES_NO} onChange={(v) => set({ dataBorder: v })} />
                <Choice label="Column width" value={options.widths} options={[['text', 'Fit the heading text'], ['equal', 'Equal, fill the page']]} onChange={(v) => set({ widths: v })}
                  hint={options.widths === 'text' ? 'Long names (e.g. StageDDESales.Status) are never cut; the page grows if needed.' : 'Long headings wrap onto two lines.'} />
              </fieldset>
              <fieldset>
                <legend>Bottom and Excel</legend>
                <Choice label="Page numbers" value={options.pageNumbers} options={YES_NO} onChange={(v) => set({ pageNumbers: v })} />
                <Choice label="Total records" value={options.totalRecords} options={YES_NO} onChange={(v) => set({ totalRecords: v })} />
                <Choice label="Excel / CSV" value={options.sheetLayout}
                  options={[['mixed', 'Headings pixel-perfect + data table'], ['grid', 'All pixel-perfect'], ['table', 'Data table only']]} onChange={(v) => set({ sheetLayout: v })}
                  hint={{ mixed: 'Top part exactly like the PDF; the data is a filterable table (recommended).', grid: 'The whole sheet looks like the PDF, footers and totals too.', table: 'Only one heading row and the data; headings above as plain rows.' }[options.sheetLayout]} />
              </fieldset>
            </div>
            <TablePreview o={options} columns={report.columns} title={report.title} reportId={report.id} />
          </div>
          <div className="row">
            <button className="btn" onClick={() => setStep('pick')}>← Other layouts</button>
            <button className="btn" onClick={() => setOptions({ ...TABLE_OPTIONS })}>Reset</button>
            <button className="btn" onClick={onClose}>Cancel</button>
            <button className="btn primary" onClick={() => apply(chosen, true)}>Create the table</button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="modal-back" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal template-modal lg" role="dialog" aria-modal="true" aria-label="Choose a layout">
        <header className="lg-head">
          <div>
            <p className="lg-kicker">▦ Layouts · {cards.length} shown</p>
            <h3>Choose a layout</h3>
            <p className="muted">Start from a layout, then change anything on the canvas. {report.columns.length ? `Your ${report.columns.length} fields are put in where they fit.` : 'No fields yet, so placeholders are used.'}</p>
          </div>
          <label className="lg-search"><span aria-hidden="true">⌕</span>
            <input ref={searchBox} type="search" placeholder="Search layouts  ( / )" value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Search layouts" />
          </label>
        </header>
        <div className="lg-body">
          <nav className="lg-tabs" aria-label="Layout groups">
            {groups.map(([name, count]) => (
              <button key={name} type="button" className={group === name ? 'on' : ''} aria-pressed={group === name} onClick={() => setGroup(name)}>
                <span>{name}</span><small>{count}</small>
              </button>
            ))}
            <button type="button" className="lg-save-btn" onClick={() => setSaving(true)} disabled={!hasContent} title={hasContent ? 'Keep this report\'s design as a layout (no data, query or adapter)' : 'Design something first'}>＋ Save this design as a layout</button>
          </nav>
          <ul className="lg-grid" role="listbox" aria-label="Layouts" ref={grid}>
            {cards.map((card, index) => (
              <li key={card.key} role="option" aria-selected={card.key === chosenKey} className="fx-rise" style={{ '--i': index }}>
                <button type="button" className={`lg-card fx-tilt ${card.key === chosenKey ? 'on' : ''}`} data-tilt="10" onClick={() => choose(card)} onDoubleClick={() => use(card)} data-key={card.key}>
                  <span className="lg-paper fx-pop">{card.design ? <MiniPage design={card.design} /> : <span className="lg-paper-wait">…</span>}</span>
                  <b>{card.name}</b>
                  <small>{card.text}</small>
                  {card.owner && <em className="lg-owner">{card.mine ? (card.team ? 'Mine · team' : 'Mine') : `by ${card.owner}`}</em>}
                </button>
              </li>
            ))}
            {!cards.length && <li className="lg-empty">{group === 'My layouts' ? 'No layouts of your own yet. Design a report, then "＋ Save this design as a layout".' : 'Nothing matches the search.'}</li>}
          </ul>
          <aside className="lg-show" aria-label="Preview">
            {chosenCard && (
              <>
                <div className="lg-stage"><div className="lg-sheet" key={chosenCard.key}>{chosenCard.design ? <MiniPage design={chosenCard.design} /> : null}</div></div>
                <h4>{chosenCard.name}</h4>
                <p className="muted">{chosenCard.text}</p>
                {chosenCard.mine && (
                  <div className="lg-mine">
                    <button type="button" className="btn sm" onClick={() => share(chosenCard)}>{chosenCard.team ? 'Make it private' : 'Share with the team'}</button>
                    <button type="button" className="btn sm danger-text" onClick={() => remove(chosenCard)}>Delete</button>
                  </div>
                )}
              </>
            )}
          </aside>
        </div>
        {onImportDesign && (
          <button type="button" className="own-banner" onClick={() => onImportDesign('')}>
            <b>Have your own design?</b> Import a PDF, Word, Illustrator file or a scan and it is rebuilt here, ready for fields →
          </button>
        )}
        {missingFields && <p className="err">The table layout needs the fields: press Read fields in Setup → 4 Fields first.</p>}
        {problem && <p className="err" role="alert">{problem}</p>}
        <div className="row lg-foot">
          <small className="muted lg-keys"><kbd>←</kbd><kbd>→</kbd> choose · <kbd>Enter</kbd> use · <kbd>/</kbd> search · <kbd>Esc</kbd> close</small>
          <button className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={missingFields || !chosenCard} onClick={() => use(chosenCard)}>{nextLabel}</button>
        </div>
        {saving && <SaveLayout design={design} title={report.title} onClose={() => setSaving(false)} onSaved={(layout) => { setSaving(false); setMine((list) => [...list, layout]); setGroup('My layouts'); setChosenKey(`my:${layout.id}`); }} />}
      </div>
    </div>
  );
}
