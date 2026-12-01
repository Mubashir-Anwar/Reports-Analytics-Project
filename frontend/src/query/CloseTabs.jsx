// Closing a Query tab (or all of them) that has changes: Save / Don't save / Cancel, like a desktop editor.
import { useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';

/**
 * `changed` = the tabs with changes, `total` = how many tabs are being closed.
 * Enter saves, Esc cancels; "Don't save" closes them and forgets the changes.
 */
export default function CloseTabsDialog({ changed, total, busy, error, onSave, onDiscard, onCancel }) {
  const saveButton = useRef(null);
  useEffect(() => { saveButton.current?.focus(); }, []);
  useEffect(() => {
    const key = (event) => { if (event.key === 'Escape' && !busy) { event.stopPropagation(); onCancel(); } };
    document.addEventListener('keydown', key, true);
    return () => document.removeEventListener('keydown', key, true);
  }, [busy, onCancel]);
  const one = changed.length === 1;
  const kind = (t) => (t.kind === 'mongo' ? (t.mode === 'aggregate' ? 'aggregation' : 'find') : t.kind === 'builder' ? 'builder' : 'SQL');
  return createPortal(
    <div className="sq-back" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onCancel(); }}>
      <div className="sq-dialog px-in q-close" role="alertdialog" aria-modal="true" aria-labelledby="qc-title" aria-describedby="qc-text">
        <div className="sq-head">
          <p className="px-kicker"><b>{changed.length}</b> — unsaved {one ? 'change' : 'changes'}</p>
          <h2 id="qc-title">{one ? `Save the changes to “${changed[0].title}”?` : `Save the changes to ${changed.length} tabs?`}</h2>
        </div>
        <p id="qc-text" className="q-close-text">
          {one ? 'This tab has changes that are not saved.' : 'These tabs have changes that are not saved.'}
          {total > changed.length && ` The other ${total - changed.length} tab${total - changed.length === 1 ? '' : 's'} will just close.`}
          {' '}If you don't save, the changes are lost.
        </p>
        {!one && (
          <ul className="q-close-list">
            {changed.map((t) => <li key={t.id}><span className="q-close-kind">{kind(t)}</span><b>{t.title}</b>{t.saved?.mine ? <em>saves into “{t.saved.name}”</em> : <em>asks for a name</em>}</li>)}
          </ul>
        )}
        {error && <p className="q-error inline" role="alert">{error}</p>}
        <div className="q-close-actions">
          <button type="button" className="btn" disabled={busy} onClick={onCancel}>Cancel</button>
          <span className="grow" />
          <button type="button" className="btn q-discard" disabled={busy} onClick={onDiscard}>Don't save</button>
          <button type="button" ref={saveButton} className="btn primary" disabled={busy} onClick={onSave}>{busy ? 'Saving…' : one ? 'Save' : 'Save all'}</button>
        </div>
      </div>
    </div>,
    document.body,
  );
}
