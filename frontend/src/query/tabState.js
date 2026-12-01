// Has a Query tab changed since it was opened or last saved, and what would "Save" keep for it?
// A tab remembers `clean`: the signature of what was in it when it was opened or saved. Moving tables around in the
// builder or changing the row limit is not a change; the query text, the stages, the find and the builder's
// tables / joins / columns / filters are.
import { buildSelect } from './sqlBuilder.js';
import { findAsStages } from './MongoView.jsx';
import { mongoCode } from '../shared/SavedQueries.jsx';

const pickFind = (find) => (find ? { filter: find.filter || '', projection: find.projection || '', sort: find.sort || '' } : null);
const stagesOf = (stages) => (stages || []).map(({ op, body, on }) => ({ op, body, on: on !== false }));

/** What is in the tab, as one string (empty when there is nothing to keep). */
export function tabSignature(tab) {
  if (!tab) return '';
  if (tab.kind === 'sql') return (tab.sql || '').trim();
  if (tab.kind === 'builder') {
    const b = tab.builder;
    if (!b || !b.tables?.length) return '';
    const { tables, limit, ...rest } = b; // eslint-disable-line no-unused-vars
    return JSON.stringify({ ...rest, tables: tables.map(({ x, y, ...t }) => t) }); // eslint-disable-line no-unused-vars
  }
  if (tab.kind === 'mongo') {
    const find = pickFind(tab.find);
    const stages = stagesOf(tab.stages);
    if (!stages.length && (!find || !(find.filter || find.projection || find.sort))) return '';
    return JSON.stringify({ find, stages });
  }
  return '';
}

/** The tab with what is in it now remembered as "clean". */
export const markClean = (tab) => ({ ...tab, clean: tabSignature(tab) });

/** True when the tab has something in it that differs from when it was opened or saved. */
export function isChanged(tab) {
  if (!tab || tab.clean === undefined) return false;
  const now = tabSignature(tab);
  return now !== '' && now !== tab.clean;
}

/** The query "Save" keeps for this tab, or null when there is nothing to save. `schema` gives the builder column types. */
export function tabQuery(tab, { schema, dialect } = {}) {
  if (tab.kind === 'sql') return tab.sql?.trim() ? { kind: 'sql', connectionId: tab.connectionId, text: tab.sql } : null;
  if (tab.kind === 'builder') {
    if (!tab.builder?.tables?.length) return null;
    const all = (schema?.schemas || []).flatMap((s) => s.tables.map((t) => ({ ...t, schema: s.name })));
    const columnType = (t, column) => all.find((x) => x.name === t?.name && (x.schema || '') === (t?.schema || ''))?.columns.find((c) => c.name === column)?.type || '';
    const { sql } = buildSelect(tab.builder, { dialect: dialect || tab.dialect, columnType });
    return sql ? { kind: 'sql', connectionId: tab.connectionId, text: sql } : null;
  }
  if (tab.kind === 'mongo') {
    const aggregate = tab.mode === 'aggregate' || (tab.stages?.length && tab.mode !== 'docs');
    const stages = aggregate && tab.stages?.length ? stagesOf(tab.stages) : findAsStages({ limit: 50, ...(tab.find || {}) });
    return { kind: 'mongo', connectionId: tab.connectionId, collection: tab.collection, text: mongoCode(tab.collection, stages), stages };
  }
  return null;
}
