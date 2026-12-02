// Design tab made easy (like Setup): start cards for an empty page, and a small "steps" strip with an example and a
// one-click button for each step. A step is ticked by itself when the design has it; the strip can be hidden.
import { useEffect, useState } from 'react';
import { addElementToBand, bandKeys, bandPresent, bandWidth, defaultElement, getBand, placeField } from './designModel.js';
import { applyTemplate } from './templates.js';
import Voxel3D from './shared/Voxel3D.jsx';
import { api } from './api.js';

const HIDE_KEY = 'design-guide-hidden';
const readHidden = () => { try { return localStorage.getItem(HIDE_KEY) === '1'; } catch { return false; } };
const writeHidden = (hidden) => { try { if (hidden) localStorage.setItem(HIDE_KEY, '1'); else localStorage.removeItem(HIDE_KEY); } catch { /* private mode */ } };

export const hasBands = (design) => bandKeys(design).some((key) => bandPresent(getBand(design, key)));
const allElements = (design) => bandKeys(design).flatMap((key) => getBand(design, key).elements);
const usesField = (design) => allElements(design).some((el) => /\$F\{/.test(`${el.expression || ''} ${el.text || ''}`) || ['table', 'crosstab', 'chart', 'list'].includes(el.type));
const noDataReport = (report) => !report.columns.length && !String(report.collection || '').trim() && !String(report.query || '').trim();

/* ---------- empty page: how do you want to start? ---------- */
/** A tiny drawing of the page each start makes (CSS only). */
function Thumb({ kind }) {
  const rows = (n) => Array.from({ length: n }, (_, i) => <i key={i} />);
  return (
    <span className={`st-thumb st-${kind}`} aria-hidden="true">
      {kind === 'table' && <><em className="st-h" /><span className="st-rows">{rows(5)}</span></>}
      {kind === 'letter' && <><em className="st-logo" /><span className="st-lines">{rows(6)}</span><em className="st-sign" /></>}
      {kind === 'own' && <><em className="st-up">⇪</em><span className="st-lines">{rows(3)}</span></>}
      {kind === 'invoice' && <><em className="st-h" /><span className="st-grid">{rows(6)}</span><em className="st-total" /></>}
      {kind === 'blank' && <span className="st-bands">{rows(3)}</span>}
    </span>
  );
}

const QUICK = [
  ['invoice', 'Invoice', '🧾'], ['challan', 'Fee challan', '🏦'], ['statement', 'Statement', '📒'],
  ['form', 'Form', '🗂️'], ['certificate', 'Certificate', '🏅'], ['blank-landscape', 'Landscape', '↔️'],
];

export function DesignStart({ report, dispatch, onTemplates, onImportDesign, onSetup, notify }) {
  const fields = report.columns;
  const title = report.title && report.title !== 'New report' ? report.title : 'My report';
  const noData = noDataReport(report);
  const apply = (id, name) => {
    dispatch({ type: 'DESIGN', update: (d) => applyTemplate(id, fields, title, d) });
    dispatch({ type: 'SELECT', selection: { kind: 'report' } });
    notify?.(`“${name}” is on the page — click anything to change it (Ctrl+Z undoes it)`, 'ok');
  };
  const cards = [
    fields.length
      ? { kind: 'table', tint: 'b', tag: 'Most used', title: 'A list of records', text: `Headings and one row per record, from your ${fields.length} field${fields.length === 1 ? '' : 's'}.`, example: `${fields.slice(0, 3).join(' · ')}${fields.length > 3 ? ' …' : ''}`, run: () => apply('table', 'Table report'), primary: true }
      : { kind: 'table', tint: 'b', tag: 'Needs data', title: 'A list of records', text: 'First choose the data in Setup; then this makes the columns for you.', example: 'a data adapter and a query in Setup first', run: onSetup },
    { kind: 'letter', tint: 'v', title: 'A letter or form', text: 'Letterhead, date, address, body and signature — one per record.', example: 'offer letter · fee challan · profile sheet', run: () => apply('letter', 'Letter') },
    { kind: 'own', tint: 'c', tag: 'Magic', title: 'Use my own design', text: 'Upload a PDF, Word or image of your page; it is rebuilt here and you mark the fields.', example: 'the bank’s statement format', run: onImportDesign },
    { kind: 'invoice', tint: 'a', title: 'Invoice, challan, statement…', text: 'Invoice, fee challan (3 copies), account statement, form, certificate and more.', example: 'every layout with a picture', run: onTemplates },
    { kind: 'blank', tint: 'g', title: 'Blank page', text: 'Title, Detail and Page Footer only. Design everything yourself.', example: 'drag elements from the Palette', run: () => apply('blank', 'Blank A4') },
  ];
  useEffect(() => {          // 1-5 pick a card (not while typing)
    const onKey = (event) => {
      if (event.ctrlKey || event.metaKey || event.altKey || /INPUT|TEXTAREA|SELECT/.test(event.target?.tagName || '') || event.target?.isContentEditable) return;
      const card = cards[Number(event.key) - 1];
      if (card?.run) { event.preventDefault(); card.run(); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });
  return (
    <div className="design-start">
      <div className="design-start-inner">
        <header className="ds2-hero px-grid px-in">
          <span className="ds2-art" aria-hidden="true"><Voxel3D bars={7} rows={3} /></span>
          <p className="px-kicker"><b>02</b> — Design · step 1</p>
          <h2>How should the page look?<span className="px-caret" aria-hidden="true" /></h2>
          <p className="muted">Pick a start. Everything can be changed afterwards on the page — nothing is fixed.</p>
          <div className="ds2-status">
            {noData
              ? <button type="button" className="ds2-pill warn" onClick={onSetup}>🔌 No data yet · choose it in Setup →</button>
              : <span className="ds2-pill ok">⚡ {fields.length} field{fields.length === 1 ? '' : 's'} ready{report.connectionId ? ` · ${report.connectionId}` : ''}</span>}
            <span className="ds2-pill">⌨️ press 1–5</span>
            <span className="ds2-pill">↩️ Ctrl+Z undoes</span>
          </div>
        </header>
        <section className="ds2-quick" aria-label="Popular layouts in one click">
          <h3>Or jump straight in <span className="muted">· one click, ready on the page</span></h3>
          <div className="ds2-chips">
            {QUICK.map(([id, name, icon]) => <button key={id} type="button" onClick={() => apply(id, name)}><span aria-hidden="true">{icon}</span>{name}</button>)}
            <button type="button" className="all" onClick={onTemplates}>All layouts →</button>
          </div>
        </section>
        <div className="start-cards ds2-cards">
          {cards.map((c, i) => (
            <button key={c.title} type="button" className={`start-card ds2-card tint-${c.tint} ${c.primary ? 'primary' : ''}`} disabled={!c.run} onClick={() => c.run?.()} style={{ '--i': i }}>
              <Thumb kind={c.kind} />
              <span className="ds2-key" aria-hidden="true">{i + 1}</span>
              {c.tag && <em className="ds2-tag">{c.tag}</em>}
              <b>{c.title}</b>
              <span>{c.text}</span>
              <small>{c.example}</small>
            </button>
          ))}
        </div>
        <details className="start-parts">
          <summary>What are Title, Detail, Page Footer…? (the parts of a page)</summary>
          <ul>
            <li><b>Title</b> — once, at the top of the first page. <i>e.g. “Monthly sales”, the logo</i></li>
            <li><b>Page Header</b> — top of every page. <i>e.g. company name, date</i></li>
            <li><b>Column Header</b> — headings above the rows. <i>e.g. Customer · City · Amount</i></li>
            <li><b>Detail</b> — repeated for every record. <i>e.g. $F{'{Customer}'} · $F{'{City}'} · $F{'{Amount}'}</i></li>
            <li><b>Page Footer</b> — bottom of every page. <i>e.g. Page 1 of 5</i></li>
            <li><b>Summary</b> — once, at the end. <i>e.g. grand total, a chart</i></li>
          </ul>
          <p className="muted">Want one part only? Right-click a part in the Outline → <b>Create Band</b>.</p>
        </details>
      </div>
    </div>
  );
}

/* ---------- the data line: which data adapter and query fill this report ---------- */
let adaptersOnce = null;      // the data adapters, read once per page (names and types for the line)
const readAdapters = () => {
  if (!adaptersOnce) adaptersOnce = api.connections('designer').then((r) => r.connections || [], () => { adaptersOnce = null; return []; });
  return adaptersOnce;
};
const firstLine = (text) => String(text || '').split('\n').map((l) => l.trim()).find(Boolean) || '';

export function DataLine({ report, design, onSetup, onQuery }) {
  const [adapters, setAdapters] = useState([]);
  useEffect(() => { let live = true; readAdapters().then((list) => { if (live) setAdapters(list); }); return () => { live = false; }; }, []);
  const noData = report.queryLanguage === 'none' || (!String(report.querySource || '').trim() && !String(report.collection || '').trim());
  if (noData) {
    return (
      <div className="data-line none" role="status">
        <span className="data-line-ico" aria-hidden="true">⛁</span>
        <span>No data: this report prints once as fixed text.</span>
        <button type="button" className="btn sm" onClick={onSetup}>Choose data in Setup →</button>
      </div>
    );
  }
  const adapter = adapters.find((a) => a.id === report.connectionId);
  const name = adapter?.name || report.connectionId || 'Default data adapter';
  const type = adapter?.type || (report.queryLanguage === 'sql' ? 'sql' : 'mongodb');
  const sql = report.queryLanguage === 'sql';
  const query = firstLine(report.querySource);
  const more = (design?.datasets || []).filter((d) => d.join).length;
  const missing = report.connectionId && adapters.length > 0 && !adapter;
  return (
    <div className={`data-line${missing ? ' missing' : ''}`} role="group" aria-label="Data of this report">
      <span className="data-line-ico" aria-hidden="true">⛁</span>
      <span className="data-line-src" title={missing ? `${report.connectionId} is not one of your data adapters` : `${name} (${type})`}>
        <i className={`data-dot${missing ? '' : ' on'}`} aria-hidden="true" /><b>{name}</b><small>{type}</small>
      </span>
      {!sql && report.collection && <><span className="sep" aria-hidden="true">›</span><span className="data-line-coll" title="Collection">{report.collection}</span></>}
      {query && (
        <button type="button" className="data-line-query" title={`${report.querySource}\n\n(click to open the query)`} onClick={onQuery || onSetup}>
          <code>{query}</code>
        </button>
      )}
      <span className="data-line-meta">{report.columns.length} field{report.columns.length === 1 ? '' : 's'}{more ? ` · +${more} joined source${more === 1 ? '' : 's'}` : ''}</span>
      <button type="button" className="btn sm quiet" onClick={onSetup} title="Change the data adapter or the query (Setup)">Change</button>
    </div>
  );
}

/* ---------- the steps strip above the page ---------- */
export function DesignSteps({ report, design, dispatch, previewed, onPreview, onSetup, onQuery, notify }) {
  const [hidden, setHidden] = useState(readHidden);
  const [open, setOpen] = useState(false);
  const fields = report.columns;
  const noData = noDataReport(report);
  const width = bandWidth(design);
  const top = ['title', 'pageHeader'].some((k) => getBand(design, k).elements.length);
  const placed = usesField(design);
  const footer = ['pageFooter', 'lastPageFooter'].some((k) => getBand(design, k).elements.length);
  const unplaced = fields.filter((f) => !allElements(design).some((el) => String(el.expression || '').includes(`$F{${f}}`)));

  const addTitle = () => {
    const text = report.title && report.title !== 'New report' ? report.title : 'Report title';
    dispatch({ type: 'DESIGN', update: (d) => addElementToBand(d, 'title', 'staticText', { text, x: 0, y: 4, width, height: 30, fontSize: 18, bold: true }).design });
    notify?.('Title added — double-click it to type your own text', 'ok');
  };
  const placeAll = () => {
    dispatch({ type: 'DESIGN', update: (d) => unplaced.reduce((acc, f) => placeField(acc, f).design, d) });
    notify?.(`${unplaced.length} field(s) placed: headings in Column Header, values in Detail`, 'ok');
  };
  const addPageNumber = () => {
    const el = { ...defaultElement('pageXofY'), x: Math.max(0, width - 140), y: 4, height: 14, fontSize: 8, color: '#64748b' };
    dispatch({ type: 'DESIGN', update: (d) => addElementToBand(d, 'pageFooter', 'textField', el).design });
    notify?.('Page number added at the bottom of every page', 'ok');
  };

  const steps = [
    { key: 'title', done: top, title: 'A title at the top', example: 'e.g. “Monthly sales — Karachi branch”', action: ['＋ Add a title', addTitle] },
    noData
      ? { key: 'fields', done: true, optional: true, title: 'Data fields (optional)', example: 'This report has no data: it prints once as fixed text. Choose data in Setup to fill it from records.', action: ['Setup →', onSetup] }
      : { key: 'fields', done: placed, title: 'Put the data on the page',
        example: fields.length ? `Drag a field from Outline → Fields into Detail; it prints as $F{${fields[0]}} for every record.` : 'Choose the data in Setup first; then its fields appear in Outline → Fields.',
        action: fields.length ? [unplaced.length === fields.length ? `＋ Place all ${fields.length} fields` : `＋ Place ${unplaced.length} more`, unplaced.length ? placeAll : null] : ['Setup →', onSetup] },
    { key: 'footer', done: footer, title: 'Page number at the bottom', example: 'e.g. “Page 2 of 7” in the Page Footer', action: ['＋ Add page number', addPageNumber] },
    { key: 'preview', done: previewed, title: 'Look at it with real data', example: 'Preview shows the real records; come back here to fix anything.', action: ['▶ Preview', onPreview] },
  ];
  const doneCount = steps.filter((s) => s.done).length;
  const next = steps.find((s) => !s.done);

  if (hidden) {
    return (
      <div className="design-steps mini">
        <DataLine report={report} design={design} onSetup={onSetup} onQuery={onQuery} />
        <button type="button" className="link-btn" onClick={() => { writeHidden(false); setHidden(false); }}>? Design steps ({doneCount}/{steps.length})</button>
      </div>
    );
  }
  return (
    <div className={`design-steps ${open ? 'open' : ''}`}>
      <DataLine report={report} design={design} onSetup={onSetup} onQuery={onQuery} />
      <div className="design-steps-head">
        <span className="steps-count" title={`${doneCount} of ${steps.length} done`}>{doneCount}/{steps.length}</span>
        <div className="steps-chips" role="list">
          {steps.map((s, i) => (
            <span key={s.key} role="listitem" className={`step-chip ${s.done ? 'done' : s === next ? 'now' : ''}`} title={s.example}>
              <span className="dot">{s.done ? '✓' : i + 1}</span>{s.title}
            </span>
          ))}
        </div>
        {next?.action?.[1] && <button type="button" className="btn sm primary" onClick={next.action[1]} title={next.example}>{next.action[0]}</button>}
        {!next && <span className="ok-text">✓ Ready — Publish it when you like</span>}
        <button type="button" className="btn sm quiet" onClick={() => setOpen((v) => !v)} aria-expanded={open}>{open ? 'Less' : 'Help'}</button>
        <button type="button" className="btn sm quiet" title="Hide the steps (they come back from “? Design steps”)" onClick={() => { writeHidden(true); setHidden(true); }}>✕</button>
      </div>
      {open && (
        <div className="design-steps-body">
          <ol>
            {steps.map((s) => (
              <li key={s.key} className={s.done ? 'done' : ''}>
                <b>{s.done ? '✓ ' : ''}{s.title}</b> <span className="muted">{s.example}</span>
                {!s.done && s.action?.[1] && <button type="button" className="btn sm" onClick={s.action[1]}>{s.action[0]}</button>}
              </li>
            ))}
          </ol>
          <p className="tips">
            <b>Tips:</b> double-click a text to type · drag from the <b>Palette</b> (right) to add a box, line, image or chart ·
            right-click anything for more · <b>Ctrl+Z</b> undoes · text with <code>$F{'{Name}'}</code> is filled from the data,
            <code>$P{'{FromDate}'}</code> from a parameter, and <code>=…</code> is a formula.
          </p>
        </div>
      )}
    </div>
  );
}
