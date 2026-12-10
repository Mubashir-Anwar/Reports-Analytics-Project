// Thin client for the FastAPI admin API. It uses the signed-in user's session cookie (set at /login);
// the server checks that account's rights (Designer, Admin, …) on every call. No token is kept in the page.
import { goSignIn, reach } from './shared/session.js';
import { downloadLater, trackDownload } from './shared/downloads.js';

export async function request(path, { method = 'GET', body, raw = false, headers: extraHeaders = {} } = {}) {
  const headers = { ...extraHeaders };
  // Signed-in writes must be JSON (a cross-site form cannot send that), so DELETE/POST without a body send {}.
  const send = body === undefined && method !== 'GET' ? {} : body;
  if (send !== undefined) headers['Content-Type'] = 'application/json';
  const response = await reach(path, { method, headers, credentials: 'same-origin', body: send === undefined ? undefined : JSON.stringify(send) });
  if (response.status === 401) goSignIn(); // the session ended: sign in again and come back to this page
  if (!response.ok) {
    let detail = response.statusText;
    let extra = null;
    let whole = null;
    try {
      const data = await response.json();
      whole = data;
      detail = typeof data.detail === 'string' ? data.detail : (data.detail?.message || JSON.stringify(data.detail));
      if (data.detail && typeof data.detail === 'object') extra = data.detail;
    } catch { /* not json */ }
    // A bare "Not Found" means the route itself is missing: the running server is an older version.
    if (response.status === 404 && (!detail || detail === 'Not Found')) {
      detail = 'The server does not have this feature (HTTP 404). It is probably still running an older version: restart the reporting service and reload this page.';
    }
    const error = new Error(detail || `HTTP ${response.status}`);
    error.status = response.status;
    error.data = extra;          // e.g. { code: 'changed-by-someone-else', savedBy, savedAt, versionNo }
    error.body = whole;          // the whole answer (e.g. Analytics' { detail, ambiguous: { dataset, options } })
    throw error;
  }
  return raw ? response : response.json();
}

/** ?folder=…: a report is <folder>/<ID> — the same ID may be in several folders (workspace and server). */
const inFolder = (folder) => (folder ? `folder=${encodeURIComponent(folder)}` : '');
const withQuery = (path, ...parts) => { const q = parts.filter(Boolean).join('&'); return q ? `${path}?${q}` : path; };

export const api = {
  // designer workspace: internal saves; nothing here is on the server until it is published
  workspace: () => request('/api/admin/workspace'),
  workspaceReport: (id, folder) => request(withQuery(`/api/admin/workspace/${encodeURIComponent(id)}`, inFolder(folder))),
  /** fromFolder = where the open draft was saved before (Setup may have moved it to another folder). */
  saveWorkspace: (definition, isNew, fromFolder) =>
    request(withQuery(`/api/admin/workspace/${encodeURIComponent(definition.id)}`, isNew ? 'create=true' : inFolder(fromFolder)), { method: 'PUT', body: definition }),
  /** open = the designer has the draft open (sent every 30 s); answers { versionNo, editingBy } */
  workspaceEditing: (id, folder, open = true) =>
    request(withQuery(`/api/admin/workspace/${encodeURIComponent(id)}/editing`, inFolder(folder)), { method: 'POST', body: { open } }),
  deleteWorkspace: (id, folder) => request(withQuery(`/api/admin/workspace/${encodeURIComponent(id)}`, inFolder(folder)), { method: 'DELETE' }),
  renameWorkspaceFolder: (path, newPath) => request('/api/admin/workspace-folders', { method: 'PUT', body: { path, newPath } }),
  createWorkspaceFolder: (path) => request('/api/admin/workspace-folders', { method: 'POST', body: { path } }),
  /** answer: { recursive } or { moveTo } ('' = top level), from the Delete folder dialog */
  deleteWorkspaceFolder: (path, answer = {}) => request('/api/admin/workspace-folders', { method: 'DELETE', body: { path, ...answer } }),
  workspaceFolderContents: (path) => request(`/api/admin/workspace-folders/contents?path=${encodeURIComponent(path)}`),
  /** draftFolder = the workspace folder of the draft; folder = the server folder it goes to. */
  publish: (id, { folder, replace }, draftFolder) =>
    request(withQuery(`/api/admin/workspace/${encodeURIComponent(id)}/publish`, inFolder(draftFolder)), { method: 'POST', body: { folder, replace } }),
  draftPreview: (definition, parameters, connectionId) =>
    request('/api/admin/drafts/preview', { method: 'POST', body: { definition, parameters, connectionId } }),
  draftRun(definition, { parameters, connectionId, format }) {
    return trackDownload(`${definition?.title || definition?.id || 'Report'}.${format || 'pdf'}`, async () => {
      const response = await request('/api/admin/drafts/run', { method: 'POST', body: { definition, parameters, connectionId, format }, raw: true });
      return response.blob();
    });
  },
  /** Export the draft as a file made on the server in the background; saved when ready (leaving the page is fine). */
  draftRunLater(definition, { parameters, connectionId, format }) {
    return downloadLater(`${definition?.title || definition?.id || 'Report'}.${format || 'pdf'}`, '/api/admin/drafts/run',
      { method: 'POST', body: { definition, parameters, connectionId, format } });
  },
  // server repository (published reports)
  report: (id, folder) => request(withQuery(`/api/admin/reports/${encodeURIComponent(id)}`, inFolder(folder))),
  folders: () => request('/api/admin/folders'),
  createFolder: (path) => request('/api/admin/folders', { method: 'POST', body: { path } }),
  deleteFolder: (path, answer = {}) => request('/api/admin/folders', { method: 'DELETE', body: { path, ...answer } }),
  folderContents: (path) => request(`/api/admin/folders/contents?path=${encodeURIComponent(path)}`),
  moveConnection: (id, folder) => request(`/api/data-sources/${encodeURIComponent(id)}/folder`, { method: 'PUT', body: { folder } }),
  reports: () => request('/api/admin/reports'),
  saveReport: (definition, isNew) =>
    isNew
      ? request('/api/admin/reports', { method: 'POST', body: definition })
      : request(`/api/admin/reports/${encodeURIComponent(definition.id)}`, { method: 'PUT', body: definition }),
  deleteReport: (id, folder) => request(withQuery(`/api/admin/reports/${encodeURIComponent(id)}`, inFolder(folder)), { method: 'DELETE' }),
  /** The data sources of one part (designer, server, analytics, query); without an area all this account may see. */
  connections: (area) => request(`/api/data-sources${area ? `?area=${area}` : ''}`),
  shareConnection: (id, shared) => request(`/api/data-sources/${encodeURIComponent(id)}/share`, { method: 'PUT', body: { shared } }),
  copyConnection: (id, area, name) => request(`/api/data-sources/${encodeURIComponent(id)}/copy`, { method: 'POST', body: { area, name } }),
  connectionTargets: (id, area) => request(`/api/data-sources/${encodeURIComponent(id)}/targets?area=${area}`),
  useConnectionIn: (id, area, connectionId) => request(`/api/data-sources/${encodeURIComponent(id)}/use-in`, { method: 'POST', body: { area, connectionId } }),
  setConnectionArea: (id, area) => request(`/api/data-sources/${encodeURIComponent(id)}/area`, { method: 'PUT', body: { area } }),
  splitConnection: (id) => request(`/api/data-sources/${encodeURIComponent(id)}/split`, { method: 'POST', body: {} }),
  systemStatus: () => request('/api/admin/system/status'),
  saveConnection: (payload) => request('/api/data-sources', { method: 'POST', body: payload }),
  testConnectionValues: (payload) => request('/api/data-sources/test', { method: 'POST', body: payload }),
  testConnection: (id) => request(`/api/data-sources/${encodeURIComponent(id)}/test`, { method: 'POST' }),
  /** Files & Sheets / SQLite / DuckDB: the uploaded files and the tables made from them. */
  sourceFiles: (id) => request(`/api/data-sources/${encodeURIComponent(id)}/files`),
  uploadSourceFile: (id, payload) => request(`/api/data-sources/${encodeURIComponent(id)}/files`, { method: 'POST', body: payload }),
  deleteSourceFile: (id, name) => request(`/api/data-sources/${encodeURIComponent(id)}/files/${encodeURIComponent(name)}`, { method: 'DELETE' }),
  readWebApi: (uri) => request('/api/data-sources/webapi', { method: 'POST', body: { uri } }),
  readSheet: (link) => request('/api/data-sources/sheet', { method: 'POST', body: { link } }),
  deleteConnection: (id) => request(`/api/data-sources/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  /** A .jrxml and the pictures it uses ({ 'logo.png': dataURL }): image elements get the matching file. */
  importJrxml: (xml, resources = {}) => request('/api/admin/jrxml/import', { method: 'POST', body: { xml, resources } }),
  /** What a .jrxml import converts, partly converts and leaves out: { title, sections: [{ title, items }] }. */
  jrxmlSupported: () => request('/api/admin/jrxml/supported'),
  /** Own fonts of this server (TrueType files): used on the canvas, in PDF and Excel. */
  fonts: () => request('/api/fonts'),
  addFont: (payload) => request('/api/fonts', { method: 'POST', body: payload }),
  /** Saved format patterns, shared by everyone who designs reports. */
  patterns: () => request('/api/admin/patterns'),
  addPattern: (payload) => request('/api/admin/patterns', { method: 'POST', body: payload }),
  changePattern: (id, payload) => request(`/api/admin/patterns/${encodeURIComponent(id)}`, { method: 'PUT', body: payload }),
  deletePattern: (id) => request(`/api/admin/patterns/${encodeURIComponent(id)}`, { method: 'DELETE', body: {} }),
  deleteFont: (id) => request(`/api/fonts/${encodeURIComponent(id)}`, { method: 'DELETE', body: {} }),
  /** Query workspace (/query): browse a data adapter and run read-only queries. */
  /** one page of the collections: { collections, total, more }; search = part of the name */
  mongoCollections: (connectionId, { search = '', offset = 0, limit = 50 } = {}) =>
    request('/api/query/mongo/collections', { method: 'POST', body: { connectionId, search, offset, limit } }),
  savedQueries: () => request('/api/query/saved'),
  saveQuery: (query) => request('/api/query/saved', { method: 'POST', body: query }),
  updateQuery: (id, query) => request(`/api/query/saved/${encodeURIComponent(id)}`, { method: 'PUT', body: query }),
  deleteQuery: (id) => request(`/api/query/saved/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  queryPeople: () => request('/api/query/saved/people'),
  // Designer → Choose a layout → My layouts / Team layouts
  layouts: () => request('/api/designer/layouts'),
  layout: (id) => request(`/api/designer/layouts/${encodeURIComponent(id)}`),
  saveLayout: (layout) => request('/api/designer/layouts', { method: 'POST', body: layout }),
  updateLayout: (id, layout) => request(`/api/designer/layouts/${encodeURIComponent(id)}`, { method: 'PUT', body: layout }),
  deleteLayout: (id) => request(`/api/designer/layouts/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  mongoFind: (body) => request('/api/query/mongo/find', { method: 'POST', body }),
  mongoAggregate: (body) => request('/api/query/mongo/aggregate', { method: 'POST', body }),
  mongoSet: (body) => request('/api/query/mongo/set', { method: 'POST', body }),
  mongoFields: (connectionId, collection) => request('/api/query/mongo/fields', { method: 'POST', body: { connectionId, collection } }),
  sqlSchema: (connectionId) => request('/api/query/sql/schema', { method: 'POST', body: { connectionId } }),
  sqlRun: (body) => request('/api/query/sql/run', { method: 'POST', body }),
  createSqlView: (body) => request('/api/query/sql/view', { method: 'POST', body }),
  createMongoView: (body) => request('/api/query/mongo/view', { method: 'POST', body }),
  modelDatasets: () => request('/api/query/model/datasets', { method: 'POST', body: {} }),
  modelJoin: (datasets, paths) => request('/api/query/model/join', { method: 'POST', body: { datasets, paths } }),
  modelSources: (sql) => request('/api/query/model/sources', { method: 'POST', body: { sql } }),
  /** The report (+ design) as a .jrxml → { xml, fileName, warnings }. */
  exportJrxml: (definition) => request('/api/admin/jrxml/export', { method: 'POST', body: definition }),
  /** An existing design (PDF, .ai, Word, PNG/JPEG as a data URL) → { page, background, elements, fields, notes, pageCount }. */
  importDesign: (file, name, mode, page, textOnTop) => request('/api/admin/designer/import-design', { method: 'POST', body: { file, name, mode, page, textOnTop } }),
  /** SQL "Read fields": the result columns from the database (LIMIT 0, no rows read). */
  queryFields: (connectionId, querySource) => request('/api/admin/query/fields', { method: 'POST', body: { connectionId, querySource } }),
  readFields: (definition, parameters, connectionId) => request('/api/admin/query/read-fields', { method: 'POST', body: { definition, parameters, connectionId } }),
  parseQuery: (language, source, parameters) =>
    request('/api/admin/query/parse', { method: 'POST', body: { language, source, parameters } }),
  preview: (id, parameters, connectionId) =>
    request(`/api/admin/reports/${encodeURIComponent(id)}/preview`, { method: 'POST', body: { parameters, connectionId } }),
  /** Run the saved report in full on a chosen data adapter; returns the file Blob. */
  runReport(id, { parameters, connectionId, format }) {
    return downloadLater(`${id}.${format || 'pdf'}`, `/api/admin/reports/${encodeURIComponent(id)}/run`,
      { method: 'POST', body: { parameters, connectionId, format } });
  },
  // administration (admin token only)
  whoami: () => request('/api/admin/whoami'),
  /** no argument: every account; { search, right, status, offset, limit }: one page and `total` */
  users: (query) => request(`/api/admin/users${query ? `?${new URLSearchParams(Object.entries(query).filter(([, v]) => v !== '' && v != null)).toString()}` : ''}`),
  createUser: (payload) => request('/api/admin/users', { method: 'POST', body: payload }),
  /** many accounts at once: { users: [...], dryRun, requireEmail } → { results, created, failed } */
  createUsers: (payload) => request('/api/admin/users/bulk', { method: 'POST', body: payload }),
  updateUser: (username, change) => request(`/api/admin/users/${encodeURIComponent(username)}`, { method: 'PUT', body: change }),
  deleteUser: (username) => request(`/api/admin/users/${encodeURIComponent(username)}`, { method: 'DELETE' }),
  /** { username: { taken, problem? }, email: …, phone: … } for the values given */
  usersAvailable: (values) => request(`/api/admin/users/available?${new URLSearchParams(values)}`),
  userGroups: () => request('/api/admin/user-groups'),
  createUserGroup: (group) => request('/api/admin/user-groups', { method: 'POST', body: group }),
  updateUserGroup: (id, group) => request(`/api/admin/user-groups/${encodeURIComponent(id)}`, { method: 'PUT', body: group }),
  deleteUserGroup: (id) => request(`/api/admin/user-groups/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  passwordResets: () => request('/api/admin/password-resets'),
  decidePasswordReset: (id, decision) => request(`/api/admin/password-resets/${encodeURIComponent(id)}/${decision}`, { method: 'POST' }),
  accountRequests: () => request('/api/admin/account-requests'),
  decideAccountRequest: (id, decision, body = {}) => request(`/api/admin/account-requests/${encodeURIComponent(id)}/${decision}`, { method: 'POST', body }),
  accessReport: () => request('/api/admin/access-report'),
  apiKeys: () => request('/api/admin/api-keys'),
  automations: () => request('/api/admin/automations'),
  createAutomation: (payload) => request('/api/admin/automations', { method: 'POST', body: payload }),
  updateAutomation: (id, payload) => request(`/api/admin/automations/${encodeURIComponent(id)}`, { method: 'PUT', body: payload }),
  deleteAutomation: (id) => request(`/api/admin/automations/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  testAutomation: (id) => request(`/api/admin/automations/${encodeURIComponent(id)}/test`, { method: 'POST' }),
  newAutomationSecret: (id) => request(`/api/admin/automations/${encodeURIComponent(id)}/secret`, { method: 'POST' }),
  automationDeliveries: (id) => request(`/api/admin/automations/${encodeURIComponent(id)}/deliveries`),
  flows: () => request('/api/admin/flows'),
  createFlow: (payload) => request('/api/admin/flows', { method: 'POST', body: payload }),
  updateFlow: (id, payload) => request(`/api/admin/flows/${encodeURIComponent(id)}`, { method: 'PUT', body: payload }),
  deleteFlow: (id) => request(`/api/admin/flows/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  runFlow: (id, data = {}) => request(`/api/admin/flows/${encodeURIComponent(id)}/run`, { method: 'POST', body: { data } }),
  flowRuns: (id) => request(`/api/admin/flows/${encodeURIComponent(id)}/runs`),
  newFlowSecret: (id) => request(`/api/admin/flows/${encodeURIComponent(id)}/secret`, { method: 'POST' }),
  logs: ({ lines, level, search }) => request(`/api/admin/logs?${new URLSearchParams({ lines, level, search })}`),
  audit: (limit) => request(`/api/admin/audit?limit=${encodeURIComponent(limit)}`),
  auditEvents: (limit) => request(`/api/admin/audit-events?limit=${encodeURIComponent(limit)}`),
  verifyAudit: () => request('/api/admin/audit-events/verify'),
  async logFile() { return (await request('/api/admin/logs/download', { raw: true })).blob(); },
  /** Custom functions: check them and run one test expression ({ value, type }). */
  tryFunction: (functions, expression, values) => request('/api/admin/designer/functions/try', { method: 'POST', body: { functions, expression, values } }),
  validateDesign: (definition) => request('/api/admin/designer/validate', { method: 'POST', body: { definition } }),
  /** Render the design as 'pdf' | 'xlsx' | 'csv' (body.format) and return the file as a Blob. */
  renderFile(body) {
    const render = async () => {
      const response = await request('/api/admin/designer/render', { method: 'POST', body, raw: true });
      return response.blob();
    };
    // the live PDF preview is not a download; an Excel/CSV file is
    const format = String(body?.format || 'pdf').toLowerCase();
    return format === 'pdf' ? render() : trackDownload(`${body?.title || 'Design'}.${format}`, render);
  },
  /** The design (with the rows it was given) as a file made on the server in the background. */
  renderFileLater(body, label) {
    return downloadLater(label || `${body?.title || 'Design'}.${body?.format || 'pdf'}`, '/api/admin/designer/render', { method: 'POST', body });
  },
};
