// What an import converts. Two views of the server's list (backend/app/importers/supported.py):
//  * FileFeatures — what one chosen file has, how many of each and what happens to them (before the import is applied);
//  * SupportedList — the whole list for a file type, loaded when opened (before a file is chosen).
import { useEffect, useRef, useState } from 'react';
import './supported.css';

const LABEL = { yes: 'Converts', partly: 'Partly', no: 'Not converted' };
const ORDER = ['no', 'partly', 'yes'];

function Status({ status }) {
  return <span className={`sup-tag ${status}`}>{LABEL[status] || status}</span>;
}

/** What this file has: totals, then each item (left out and partly first, since those need a look). */
export function FileFeatures({ features }) {
  if (!features?.found?.length) return null;
  const { summary = {}, found } = features;
  const groups = ORDER.map((status) => [status, found.filter((item) => item.status === status)]).filter(([, items]) => items.length);
  return (
    <section className="sup-file" aria-label="What this file has">
      <p className="sup-totals">
        {ORDER.slice().reverse().map((status) => (
          <span key={status} className={`sup-total ${status}`}><b>{summary[status] || 0}</b> {LABEL[status].toLowerCase()}</span>
        ))}
      </p>
      {groups.map(([status, items]) => (
        <details key={status} className={`sup-group ${status}`} open={status !== 'yes'}>
          <summary><Status status={status} /> {items.length} kind{items.length === 1 ? '' : 's'}</summary>
          <ul className="sup-items">
            {items.map((item) => (
              <li key={item.key}>
                <span className="sup-name">{item.name}</span>
                <span className="sup-count">× {item.count}</span>
                {item.note && <span className="sup-note">{item.note}</span>}
              </li>
            ))}
          </ul>
        </details>
      ))}
    </section>
  );
}

/** The whole list for one file type; `load` is called the first time it is opened. */
export function SupportedList({ title = 'What converts', load, startOpen = false }) {
  const [list, setList] = useState(null);
  const [error, setError] = useState('');
  const started = useRef(false);
  const fetchList = () => { if (started.current) return; started.current = true; load().then(setList).catch((failure) => setError(failure.message || 'The list could not be loaded')); };
  useEffect(() => { if (startOpen) fetchList(); }, [startOpen]); // eslint-disable-line react-hooks/exhaustive-deps -- once
  const open = (event) => { if (event.currentTarget.open) fetchList(); };
  return (
    <details className="sup-list" onToggle={open} open={startOpen || undefined}>
      <summary>{title}</summary>
      {error && <p className="sup-error">{error}</p>}
      {!list && !error && <p className="muted">Loading…</p>}
      {list && (
        <div>
          {list.title && <p className="muted">{list.title}</p>}
          {list.sections.map((section) => (
            <div key={section.title} className="sup-section">
              <h4>{section.title}</h4>
              <ul className="sup-items">
                {section.items.map((item) => (
                  <li key={item.key}>
                    <Status status={item.status} />
                    <span className="sup-name">{item.name}</span>
                    {item.note && <span className="sup-note">{item.note}</span>}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
    </details>
  );
}
