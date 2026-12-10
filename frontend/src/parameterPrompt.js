// Report parameters from plain words: "Start date, End date, Branch (KHI, LHR), Minimum amount optional" becomes four
// parameters with a name, a label, a type and their checks. Nothing is sent anywhere: the words are read here.
import { PATTERN_PRESETS } from './relativeDates.js';

/** "StartDate" → "Start date" */
export const labelFrom = (name) => String(name || '').replace(/_/g, ' ').replace(/([a-z0-9])([A-Z])/g, '$1 $2').toLowerCase().replace(/^./, (c) => c.toUpperCase());

/** "Start date" → "StartDate" (what the query writes as $P{StartDate}) */
export function nameFrom(label) {
  const words = String(label || '').normalize('NFKD').replace(/[^A-Za-z0-9]+/g, ' ').trim().split(' ').filter(Boolean);
  const name = words.map((w) => w[0].toUpperCase() + w.slice(1)).join('').slice(0, 64);
  return /^\d/.test(name) ? `P${name}`.slice(0, 64) : name;
}

const USED = /\$P!?\{(\w+)\}|\$X\{\s*\w+\s*,\s*[^,}]+,\s*(\w+)\s*\}/g;
/** The parameter names a query and a collection name use, in order, once each. */
export const namesInQuery = (report) => [...new Set([...`${report?.collection || ''}\n${report?.querySource || ''}`.matchAll(USED)].map((m) => m[1] || m[2]))];

/** Splits at commas, semicolons, new lines, "and" / "aur", but not inside ( … ). */
function pieces(text) {
  const out = [];
  let depth = 0;
  let now = '';
  const flat = String(text || '').replace(/\r/g, '');
  for (let i = 0; i < flat.length; i += 1) {
    const c = flat[i];
    if (c === '(' || c === '[') depth += 1;
    if (c === ')' || c === ']') depth = Math.max(0, depth - 1);
    const and = depth === 0 ? /^\s(?:and|aur|&)\s/i.exec(flat.slice(i, i + 6)) : null;
    if (depth === 0 && (c === ',' || c === ';' || c === '\n')) { out.push(now); now = ''; } else if (and) { out.push(now); now = ''; i += and[0].length - 1; } else now += c;
  }
  out.push(now);
  return out.map((p) => p.replace(/^[\s\-*•\d.)]*(?=[A-Za-z$])/, '').trim()).filter(Boolean);
}

const TYPE_WORD = { date: 'date', text: 'string', string: 'string', number: 'number', decimal: 'number', amount: 'number', integer: 'integer', 'whole number': 'integer', int: 'integer', 'yes/no': 'boolean', 'yes / no': 'boolean', 'true/false': 'boolean', boolean: 'boolean' };

function typeOf(words) {
  if (/\b(cnic|nic|iban|account|phone|mobile|contact|code|email|e-mail|name|id|identifier|reference|ref|serial|branch|city|status|card)\b/.test(words)) return 'string';
  if (/\b(date|tareekh|tarikh|day from|day to|dob)\b|^(from|to)$/.test(words)) return 'date';
  if (/\b(yes\s*\/?\s*no|active|is|has|show|include|only)\b/.test(words)) return 'boolean';
  if (/\b(year|saal|month number|days|count|quantity|qty|age|umar|top|rows|records|how many)\b/.test(words)) return 'integer';
  if (/\b(amount|raqam|price|rate|percent|percentage|balance|total|number|limit|minimum|maximum|min|max|salary|value)\b/.test(words)) return 'number';
  return 'string';
}

/** One piece of the text → a parameter, or null. */
function parameter(piece, queryNames) {
  let text = piece.replace(/\$P!?\{(\w+)\}/g, (_, name) => labelFrom(name));
  const p = {};
  const optional = /\b(optional|ikhtiyari|not required|if any|can be empty|zaroori nahi)\b/i.test(text);
  text = text.replace(/\b(optional|ikhtiyari|not required|if any|can be empty|zaroori nahi|required|zaroori|mandatory|lazmi)\b|\*/gi, ' ');
  const given = /(?:\bdefault\b\s*[:=]?|=)\s*["']?([^"'()]+?)["']?\s*$/i.exec(text.replace(/\([^)]*\)\s*$/, ''));
  if (given) { p.default = given[1].trim(); text = text.replace(given[0], ' '); }
  let values = [];
  text = text.replace(/[([]([^)\]]*)[)\]]/g, (_, inside) => {
    const kind = TYPE_WORD[inside.trim().toLowerCase()];
    if (kind) p.type = kind;
    else { const list = inside.split(/[,/|;]|\bor\b|\bya\b/i).map((v) => v.replace(/^["'\s]+|["'\s]+$/g, '')).filter(Boolean); if (list.length > 1) values = list; }
    return ' ';
  });
  const colon = /^([^:]+):\s*(.+)$/.exec(text);
  if (colon && !values.length) {
    const kind = TYPE_WORD[colon[2].trim().toLowerCase()];
    const list = colon[2].split(/[/|]/).map((v) => v.trim()).filter(Boolean);
    if (kind) p.type = kind; else if (list.length > 1) values = list;
    text = colon[1];
  }
  const said = /\bas (?:a )?(date|text|number|integer|yes\/no)\b/i.exec(text);
  if (said) { p.type = TYPE_WORD[said[1].toLowerCase()]; text = text.replace(said[0], ' '); }
  text = text.replace(/\s+/g, ' ').trim().replace(/^(the|a|an)\s+/i, '');
  const name = nameFrom(text);
  if (!name || !/[A-Za-z]/.test(name)) return null;
  const words = labelFrom(text).toLowerCase();
  const type = p.type || (values.length ? 'string' : typeOf(words));
  const known = queryNames.find((n) => n.toLowerCase() === name.toLowerCase());
  const out = { name: known || name, label: text[0].toUpperCase() + text.slice(1), type, required: !optional };
  if (values.length && type !== 'date' && type !== 'boolean') out.allowedValues = [...new Set(values)];
  if (type === 'date') {
    if (/\b(start|from|begin|shuru)\b/.test(words)) out.default = '{monthStart}';
    if (/\b(end|to|till|until|akhri)\b/.test(words)) out.default = '{today}';
  }
  if (type === 'string' && !values.length) {
    const preset = PATTERN_PRESETS.find(([, title]) => (/\bcnic\b/.test(words) && /^CNIC/.test(title)) || (/\b(mobile|phone)\b/.test(words) && /^Mobile/.test(title)) || (/\be-?mail\b/.test(words) && /^Email/.test(title)));
    if (preset) Object.assign(out, { pattern: preset[0], patternMessage: preset[2] });
    if (/\b(cnic|account|iban|card)\b/.test(words)) out.sensitive = true;
  }
  if (p.default !== undefined && type !== 'date') {
    if (type === 'integer' || type === 'number') { if (Number.isFinite(Number(p.default))) out.default = Number(p.default); }
    else if (type === 'boolean') out.default = /^(yes|true|1|haan)$/i.test(p.default);
    else if (!out.allowedValues || out.allowedValues.includes(p.default)) out.default = p.default;
  }
  return out;
}

const RANGE = /\b(?:(?:start|from)\s*(?:date\s*)?(?:and|to|aur|se|-|\/|&)\s*(?:end|to)?\s*date|date\s*range|tareekh\s*se\s*tareekh)\b/gi;

/** "Start date, Branch (KHI, LHR)" → parameters, without those the report already has. */
export function parametersFrom(text, existing = [], queryNames = []) {
  const taken = new Set(existing.map((p) => String(p.name).toLowerCase()));
  const out = [];
  pieces(String(text || '').replace(RANGE, 'Start date, End date')).forEach((piece) => {
    const p = parameter(piece, queryNames);
    if (!p || taken.has(p.name.toLowerCase())) return;
    taken.add(p.name.toLowerCase());
    out.push(p);
  });
  return out.slice(0, 40);
}

/** A parameter for a name a query already uses. */
export const parameterNamed = (name) => ({ ...(parameter(labelFrom(name), [name]) || { type: 'string', required: true }), name, label: labelFrom(name) });
