// Many accounts at once: reading a CSV (or cells pasted from a spreadsheet) into rows, and writing the result back.
// No library: a small CSV reader that knows quotes ("a, b"), doubled quotes ("") and new lines inside quotes.

/** Split CSV / TSV text into rows of cells. The separator is guessed from the first line (tab, ; or ,). */
export function readTable(text) {
  const source = String(text || '').replace(/^﻿/, '');
  const first = source.split(/\r?\n/, 1)[0] || '';
  const sep = first.includes('\t') ? '\t' : (first.split(';').length > first.split(',').length ? ';' : ',');
  const rows = [];
  let row = [];
  let cell = '';
  let quoted = false;
  for (let i = 0; i < source.length; i += 1) {
    const ch = source[i];
    if (quoted) {
      if (ch === '"' && source[i + 1] === '"') { cell += '"'; i += 1; }
      else if (ch === '"') quoted = false;
      else cell += ch;
    } else if (ch === '"' && cell === '') quoted = true;
    else if (ch === sep) { row.push(cell); cell = ''; }
    else if (ch === '\n' || ch === '\r') {
      if (ch === '\r' && source[i + 1] === '\n') i += 1;
      row.push(cell); rows.push(row); row = []; cell = '';
    } else cell += ch;
  }
  if (cell !== '' || row.length) { row.push(cell); rows.push(row); }
  return rows.map((r) => r.map((c) => c.trim())).filter((r) => r.some((c) => c !== ''));
}

const HEADERS = {
  username: ['username', 'user', 'user name', 'login', 'sign in', 'userid', 'user id'],
  fullName: ['fullname', 'full name', 'name', 'display name'],
  email: ['email', 'e-mail', 'mail', 'email address', 'e-mail address'],
  phone: ['phone', 'mobile', 'phone number', 'cell'],
  password: ['password', 'first password', 'pass'],
  rights: ['rights', 'right', 'access', 'roles', 'role', 'permissions'],
  superAdmin: ['superadmin', 'super admin', 'super'],
};
const ORDER = ['username', 'fullName', 'email', 'phone', 'rights', 'password'];
const field = (name) => Object.keys(HEADERS).find((key) => HEADERS[key].includes(name.toLowerCase().replace(/[_]/g, ' ').trim()));
const yes = (value) => /^(1|y|yes|true|x|✓|haan|ha)$/i.test(String(value || '').trim());

/** Rights written as ids or labels ("designer; Report Server | query"): the known ids, and the words not understood. */
export function readRights(text, allRights) {
  const known = [];
  const unknown = [];
  for (const word of String(text || '').split(/[;|,/+]+/).map((w) => w.trim()).filter(Boolean)) {
    const low = word.toLowerCase();
    // only a whole id or label counts: a guess could give someone the Admin right by mistake
    const right = allRights.find((r) => r.id === low || r.label.toLowerCase() === low);
    if (!right) unknown.push(word);
    else if (!known.includes(right.id)) known.push(right.id);
  }
  return { known, unknown };
}

/**
 * Rows of cells → account rows. With a header row its names decide the columns (any order); without one the order is
 * username, full name, e-mail, phone, rights, password. Rows without rights get `defaultRights`.
 */
export function rowsFromTable(cells, { allRights, defaultRights = [] }) {
  if (!cells.length) return [];
  const header = cells[0].map(field);
  const hasHeader = header.filter(Boolean).length >= 2 || header[0] === 'username';
  const columns = hasHeader ? header : ORDER;
  const body = hasHeader ? cells.slice(1) : cells;
  return body.map((cellsOfRow) => {
    const row = { username: '', fullName: '', email: '', phone: '', password: '', rights: [...defaultRights], superAdmin: false, note: '' };
    cellsOfRow.forEach((value, i) => {
      const key = columns[i];
      if (!key) return;
      if (key === 'rights') {
        const { known, unknown } = readRights(value, allRights);
        if (value.trim()) row.rights = known;
        if (unknown.length) row.note = `Not a right: ${unknown.join(', ')}`;
      } else if (key === 'superAdmin') row.superAdmin = yes(value);
      else row[key] = value;
    });
    return row;
  });
}

const quote = (value) => {
  const text = String(value ?? '');
  return /[",\n\r;]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
};
/** Rows of values → CSV text (with a header). */
export const toCsv = (header, rows) => [header, ...rows].map((r) => r.map(quote).join(',')).join('\r\n');

/** Give the browser a text file to save (made here, nothing is sent anywhere). */
export function saveText(name, text, type = 'text/csv') {
  const url = URL.createObjectURL(new Blob(['﻿', text], { type: `${type};charset=utf-8` }));
  const link = Object.assign(document.createElement('a'), { href: url, download: name });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
