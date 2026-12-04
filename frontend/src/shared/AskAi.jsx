// Ask AI: a chat panel from the navigation bar, for accounts with the Ask AI right. The assistant runs on the
// organisation's own model server (Admin → AI) and answers only with what this person may see; the tools it used are
// listed under each answer. The conversation lives in this tab only (sessionStorage), never on the server.
import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { request } from '../api.js';
import './ask-ai.css';

const KEEP = 'ask-ai-chat';
const read = () => { try { return JSON.parse(sessionStorage.getItem(KEEP) || '[]'); } catch { return []; } };
const keep = (items) => { try { sessionStorage.setItem(KEEP, JSON.stringify(items.slice(-40))); } catch { /* storage off */ } };

/** The button in the bar (only with the right) and its panel. */
export default function AskAi({ me }) {
  const [open, setOpen] = useState(false);
  if (!me || !(me.rights || []).includes('ai')) return null;
  return (
    <>
      <button type="button" className="fx-icon-btn ask-ai-btn" aria-expanded={open} aria-label="Ask AI" title="Ask AI" onClick={() => setOpen(!open)}>
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M12 3l1.8 4.6L18.5 9l-4.7 1.6L12 15l-1.8-4.4L5.5 9l4.7-1.4zM18 15l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8zM6 16l.6 1.4L8 18l-1.4.6L6 20l-.6-1.4L4 18l1.4-.6z" />
        </svg>
      </button>
      {open && createPortal(<AskAiPanel onClose={() => setOpen(false)} />, document.body)}
    </>
  );
}

function AskAiPanel({ onClose }) {
  const [status, setStatus] = useState(null);
  const [items, setItems] = useState(read);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const list = useRef(null);
  const box = useRef(null);

  useEffect(() => { request('/api/ai/status').then(setStatus).catch((e) => setError(e.message)); }, []);
  useEffect(() => { keep(items); list.current?.scrollTo(0, list.current.scrollHeight); }, [items, busy]);
  useEffect(() => {
    const key = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', key);
    box.current?.focus();
    return () => window.removeEventListener('keydown', key);
  }, [onClose]);

  const send = async (e) => {
    e?.preventDefault();
    const question = text.trim();
    if (!question || busy) return;
    const next = [...items, { role: 'user', content: question }];
    setItems(next); setText(''); setBusy(true); setError('');
    try {
      const answer = await request('/api/ai/chat', { method: 'POST', body: { messages: next.map(({ role, content }) => ({ role, content })) } });
      setItems([...next, { role: 'assistant', content: answer.reply, steps: answer.steps, notes: answer.notes,
        actions: (answer.actions || []).map((a) => ({ ...a, state: 'waiting' })) }]);
    } catch (failure) { setError(failure.message); } finally { setBusy(false); }
  };

  // A proposed change: only Yes sends it, from this browser to the app's own endpoint (rights are checked there again).
  // The outcome is added to the conversation, so the next question knows what was done.
  const decide = async (at, action, yes) => {
    const mark = (changes, note) => setItems((now) => {
      const copy = now.map((item, index) => (index !== at ? item : {
        ...item, actions: item.actions.map((a) => (a.id === action.id ? { ...a, ...changes } : a)),
      }));
      return note ? [...copy, { role: 'assistant', content: note, outcome: true }] : copy;
    });
    // the answer goes in the audit trail too ("ai.proposal.yes" / "ai.proposal.no"), next to the change it caused
    const record = (answer, outcome, message = '') => request('/api/ai/decision', { method: 'POST', body: { proposal: action.id, answer, outcome, message } }).catch(() => {});
    if (!yes) { mark({ state: 'declined' }, `Not done (you said No): ${action.title}.`); record('no', 'declined'); return; }
    if (!/^\/api\//.test(action.path) || !['POST', 'PUT'].includes(action.method)) { mark({ state: 'failed', message: 'Not a change Ask AI may make' }); return; }
    mark({ state: 'sending' });
    try {
      const result = await request(action.path, { method: action.method, body: action.body, headers: { 'X-AI-Proposal': action.id } });
      mark({ state: 'done', link: linkFor(action, result) }, `Done: ${action.title}.`);
      record('yes', 'done');
      window.dispatchEvent(new CustomEvent('ask-ai-changed', { detail: { area: action.area } }));   // the page reloads its lists
    } catch (failure) {
      mark({ state: 'failed', message: failure.message }, `Failed: ${action.title}: ${failure.message}`);
      record('yes', 'failed', failure.message);
    }
  };

  const off = status && !status.enabled;
  return (
    <aside className="ask-ai" role="dialog" aria-label="Ask AI">
      <header className="ask-ai-head">
        <div><b>Ask AI</b>{status?.model && <small className="muted"> · {status.model}</small>}</div>
        <div className="ask-ai-head-actions">
          {items.length > 0 && <button type="button" className="btn sm" onClick={() => { setItems([]); setError(''); }}>New chat</button>}
          <button type="button" className="fx-icon-btn" aria-label="Close" onClick={onClose}>✕</button>
        </div>
      </header>
      <div className="ask-ai-list" ref={list}>
        {items.length === 0 && (
          <div className="ask-ai-empty">
            {off ? <p>Ask AI is off. An administrator can turn it on in Admin → AI.</p> : (
              <>
                <p>Ask about {areasOf(status?.tools || [])}. The answer uses only what you may see. When you ask for a change, it shows a card first and nothing changes until you press Yes.</p>
                {status && (
                  <p className="muted small">
                    {status.tools.length ? toolsLine(status.tools) : 'You have no data rights yet (Run reports or Query), so it can only talk.'}
                    {status.mcpServers?.length ? ` · and the tools of ${status.mcpServers.join(', ')}` : ''}
                  </p>
                )}
                <div className="ask-ai-ideas">
                  {ideasFor(status?.tools || []).map((idea) => (
                    <button key={idea} type="button" className="btn sm" onClick={() => setText(idea)}>{idea}</button>
                  ))}
                </div>
              </>
            )}
          </div>
        )}
        {items.map((item, index) => (
          <div key={index} className={`ask-ai-msg ${item.role}`}>
            <div className="ask-ai-text">{item.role === 'assistant' ? <Reply text={item.content} /> : item.content}</div>
            {item.steps?.length > 0 && (
              <p className="ask-ai-steps">Looked at: {item.steps.map((s) => `${s.tool}${s.ok ? '' : ' (refused)'}`).join(' → ')}</p>
            )}
            {item.notes?.map((note) => <p key={note} className="ask-ai-steps warn">{note}</p>)}
            {item.actions?.map((action) => <ActionCard key={action.id} action={action} onDecide={(yes) => decide(index, action, yes)} />)}
          </div>
        ))}
        {busy && <div className="ask-ai-msg assistant"><div className="ask-ai-text ask-ai-thinking">Thinking<span>.</span><span>.</span><span>.</span></div></div>}
      </div>
      {error && <p className="err ask-ai-error" role="alert">{error}</p>}
      <form className="ask-ai-form" onSubmit={send}>
        <textarea ref={box} rows={2} value={text} disabled={off} placeholder={off ? 'Ask AI is off' : 'Ask a question… (Enter sends, Shift+Enter: new line)'}
          onChange={(e) => setText(e.target.value)} maxLength={8000}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) send(e); }} />
        <button type="submit" className="btn primary" disabled={busy || off || !text.trim()}>Send</button>
      </form>
    </aside>
  );
}

/** "your reports, dashboards and pipelines": the parts this person's tools reach. */
function areasOf(tools) {
  const parts = [['list_reports', 'reports'], ['run_sql', 'the Query databases'], ['list_dashboards', 'dashboards and datasets'],
    ['list_pipelines', 'pipelines'], ['list_drafts', 'Designer drafts'], ['list_schedules', 'schedules and runs']]
    .filter(([tool]) => tools.includes(tool)).map(([, label]) => label);
  if (!parts.length) return 'anything you may see';
  return `your ${parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}` : parts[0]}`;
}

/** "It may look with 20 tools and propose 8 kinds of change." */
function toolsLine(tools) {
  const proposes = tools.filter((t) => t.startsWith('propose_')).length;
  const looks = tools.length - proposes;
  return `It may look with ${looks} tool${looks === 1 ? '' : 's'}${proposes ? ` and propose ${proposes} kind${proposes === 1 ? '' : 's'} of change` : ''}.`;
}

/** A few first questions, for the parts this person may use. */
function ideasFor(tools) {
  const ideas = [['list_reports', 'Which reports can I run?'], ['list_dashboards', 'Which dashboards can I open?'],
    ['list_pipelines', 'Did any pipeline fail?'], ['list_drafts', 'Which drafts are not published yet?'],
    ['list_runs', 'Show my failed runs']].filter(([tool]) => tools.includes(tool)).map(([, text]) => text);
  return ideas.length ? ideas.slice(0, 4) : ['Which reports can I run?'];
}

/** Where to look at a change once it is made. */
function linkFor(action, result) {
  const dashboard = result?.dashboard?.id;
  if (dashboard) return { href: `/analytics#dash/${encodeURIComponent(dashboard)}`, label: 'Open the dashboard' };
  const dataset = result?.dataset?.id;
  if (dataset) return { href: `/analytics#ds/${encodeURIComponent(dataset)}`, label: 'Open the dataset' };
  if (action.area === 'Designer') return { href: '/designer', label: 'Open the Designer' };
  if (action.area === 'Server') return { href: '/server', label: 'Open the Report Server' };
  return null;
}

/** A change the assistant proposes: what it will do, and Yes / No. Nothing happens before Yes. */
function ActionCard({ action, onDecide }) {
  const { state } = action;
  return (
    <div className={`ask-ai-action ${state}`} role="group" aria-label={`Proposed change: ${action.title}`}>
      <div className="ask-ai-action-head"><span className="ask-ai-action-area">{action.area}</span><b>{action.title}</b></div>
      <p>{action.summary}</p>
      {action.details?.length > 0 && <ul>{action.details.map((line) => <li key={line}>{line}</li>)}</ul>}
      {state === 'waiting' && (
        <div className="ask-ai-action-buttons">
          <button type="button" className="btn primary sm" onClick={() => onDecide(true)}>Yes, do it</button>
          <button type="button" className="btn sm" onClick={() => onDecide(false)}>No</button>
        </div>
      )}
      {state === 'sending' && <p className="ask-ai-steps">Doing it…</p>}
      {state === 'done' && <p className="ai-ok small">Done.{action.link && <> <a href={action.link.href}>{action.link.label}</a></>}</p>}
      {state === 'declined' && <p className="ask-ai-steps">Not done: you said No.</p>}
      {state === 'failed' && <p className="err small" role="alert">Not done: {action.message}</p>}
    </div>
  );
}

/** The model's answer: plain text, with Markdown tables (| a | b |) drawn as tables. Nothing else is interpreted. */
function Reply({ text }) {
  const blocks = [];
  text.split('\n').forEach((line) => {
    const row = /^\s*\|.*\|\s*$/.test(line);
    const last = blocks[blocks.length - 1];
    if (row && last?.table) last.lines.push(line);
    else if (row) blocks.push({ table: true, lines: [line] });
    else if (last && !last.table) last.lines.push(line);
    else blocks.push({ table: false, lines: [line] });
  });
  const cells = (line) => line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim());
  return blocks.map((block, index) => {
    if (!block.table) return <span key={index}>{block.lines.join('\n').replace(/^\n+|\n+$/g, '')}</span>;
    const rows = block.lines.filter((line) => !/^\s*\|[\s:|-]+\|\s*$/.test(line)).map(cells);
    const [head, ...body] = rows;
    return (
      <div key={index} className="ask-ai-table">
        <table>
          <thead><tr>{head.map((c, i) => <th key={i}>{c}</th>)}</tr></thead>
          <tbody>{body.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
        </table>
      </div>
    );
  });
}
