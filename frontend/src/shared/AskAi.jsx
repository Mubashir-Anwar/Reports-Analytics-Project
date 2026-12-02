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
      setItems([...next, { role: 'assistant', content: answer.reply, steps: answer.steps, notes: answer.notes }]);
    } catch (failure) { setError(failure.message); } finally { setBusy(false); }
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
                <p>Ask about your reports{status?.tools?.includes('run_sql') ? ' and the Query databases' : ''}. The answer uses only what you may see.</p>
                {status && (
                  <p className="muted small">
                    {status.tools.length ? `It may use: ${status.tools.join(', ')}` : 'You have no data rights yet (Run reports or Query), so it can only talk.'}
                    {status.mcpServers?.length ? ` · and the tools of ${status.mcpServers.join(', ')}` : ''}
                  </p>
                )}
                <div className="ask-ai-ideas">
                  {['Which reports can I run?', 'What parameters does the first one need?'].map((idea) => (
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
