// The aggregation helper: what each stage does in plain words, and the text a stage gets from a filled-in form.
import { buildMongo, newFilter, onlyType, ready } from './queryHelper.js';

const q = (text) => JSON.stringify(String(text));
const ref = (field) => q(`$${String(field).replace(/^\$/, '')}`);
/** A field path as the name of a result column: "Customer.City" → "City". */
const short = (path) => String(path || '').split('.').pop().replace(/[^\w]/g, '') || 'value';
const block = (lines) => `{\n  ${lines.join(',\n  ')}\n}`;

/** op → { what, tip, like }: what it does, one tip, an example. */
export const ABOUT = {
  $match: { what: 'Keeps only the documents that fit your conditions.', tip: 'Put it first: fewer documents go on, so the rest runs faster.', like: '{ Status: "Open", Amount: { $gte: 1000 } }' },
  $project: { what: 'Chooses which fields are shown.', tip: '1 shows a field. _id is shown unless you write _id: 0.', like: '{ _id: 0, Name: 1, Amount: 1 }' },
  $group: { what: 'Puts documents with the same value together, and counts or adds them up.', tip: 'The value you group by becomes _id in the result.', like: '{ _id: "$Branch", total: { $sum: "$Amount" } }' },
  $sort: { what: 'Puts the documents in order.', tip: '1 is A to Z or smallest first; -1 is Z to A or largest first.', like: '{ Amount: -1 }' },
  $limit: { what: 'Keeps only the first few documents.', tip: 'After $sort it gives a top 10.', like: '10' },
  $skip: { what: 'Leaves out the first few documents.', tip: 'Use it after $sort.', like: '20' },
  $unwind: { what: 'Opens a list: one document for each item in it.', tip: 'A document with an empty list is dropped, unless you keep it.', like: '"$Items"' },
  $lookup: { what: 'Brings in matching documents from another collection.', tip: 'The matches come as a list: add $unwind after it to open the list.', like: '{ from: "Branches", localField: "BranchCode", foreignField: "Code", as: "branch" }' },
  $addFields: { what: 'Adds a new field, worked out from others.', tip: 'A field name in a formula starts with $.', like: '{ total: { $multiply: ["$Price", "$Quantity"] } }' },
  $set: { what: 'Adds a new field, or changes one.', tip: 'The same as $addFields. The database itself is not changed.', like: '{ Checked: true }' },
  $unset: { what: 'Hides fields.', tip: 'Everything else stays. The database itself is not changed.', like: '["Password", "Notes"]' },
  $count: { what: 'Counts the documents that reach this stage.', tip: 'The result is one document.', like: '"total"' },
  $sortByCount: { what: 'Counts how many documents each value has, most first.', tip: 'A short form of $group and $sort.', like: '"$Status"' },
  $replaceRoot: { what: 'Makes an inner object the whole document.', tip: 'Every document must have that object.', like: '{ newRoot: "$Customer" }' },
  $bucket: { what: 'Counts documents in ranges you choose, such as 0–100 and 100–1000.', tip: 'Write the edges in order; “default” takes the rest.', like: '{ groupBy: "$Amount", boundaries: [0, 100, 1000], default: "other" }' },
  $facet: { what: 'Runs several small pipelines on the same documents at once.', tip: 'Each one gives its own list in the result.', like: '{ byBranch: [{ $sortByCount: "$Branch" }], byStatus: [{ $sortByCount: "$Status" }] }' },
  $sample: { what: 'Takes a few documents at random.', tip: 'Handy to look around in a big collection.', like: '{ size: 20 }' },
};

export const SUMS = [['count', 'How many'], ['sum', 'Total of'], ['avg', 'Average of'], ['min', 'Smallest'], ['max', 'Largest'], ['first', 'First'], ['push', 'List of']];
export const FORMULAS = [['multiply', 'A × B'], ['add', 'A + B'], ['subtract', 'A − B'], ['divide', 'A ÷ B'], ['concat', 'A and B as one text'], ['upper', 'A in capitals'], ['year', 'Year of A'], ['month', 'Month of A'], ['value', 'A fixed value']];

const measure = (m) => {
  if (m.fn === 'count') return [m.name || 'count', '{ $sum: 1 }'];
  if (!m.field) return null;
  return [m.name || `${m.fn === 'sum' ? 'total' : m.fn}${short(m.field)}`, `{ $${m.fn}: ${ref(m.field)} }`];
};
const key = (name) => (/^[A-Za-z_$][\w$]*$/.test(name) ? name : q(name));

/** A day, month or year out of a date field; a date kept as text ("2025-09-28T…") is cut instead. */
function dated(field, part, types) {
  const size = { day: 10, month: 7, year: 4 }[part];
  const format = { day: '%Y-%m-%d', month: '%Y-%m', year: '%Y' }[part];
  return onlyType(types[field]) === 'str' ? `{ $substrCP: [${ref(field)}, 0, ${size}] }` : `{ $dateToString: { format: "${format}", date: ${ref(field)} } }`;
}
const grouped = (field, part, types) => (part && field ? dated(field, part, types) : field ? ref(field) : 'null');

/** The text of a stage from its form (v), or '' while something is missing. types: { path: { str: n, … } } */
export function buildStage(op, v, types = {}) {
  switch (op) {
    case '$match': return buildMongo({ match: v.match || 'and', filters: (v.filters || []).filter(ready), fields: [], sort: [] }, types).filter;
    case '$group': {
      const groups = (v.by || []).filter((g) => g.field);
      const id = groups.length > 1 ? `{ ${groups.map((g) => `${key(short(g.field))}: ${grouped(g.field, g.part, types)}`).join(', ')} }` : grouped(groups[0]?.field, groups[0]?.part, types);
      const measures = (v.measures || [{ fn: 'count' }]).map(measure).filter(Boolean);
      return groups.length || v.measures?.length ? block([`_id: ${id}`, ...measures.map(([name, text]) => `${key(name)}: ${text}`)]) : '';
    }
    case '$project': return (v.fields || []).length ? block([...(v.id ? [] : ['_id: 0']), ...v.fields.filter((f) => f !== '_id').map((f) => `${key(f)}: 1`)]) : '';
    case '$unset': return (v.fields || []).length ? (v.fields.length > 1 ? `[${v.fields.map(q).join(', ')}]` : q(v.fields[0])) : '';
    case '$sort': return (v.sort || []).some((s) => s.field) ? `{ ${v.sort.filter((s) => s.field).map((s) => `${key(s.field)}: ${s.dir === 'desc' ? -1 : 1}`).join(', ')} }` : '';
    case '$limit': case '$skip': return Number(v.n) > 0 ? String(Math.floor(Number(v.n))) : '';
    case '$sample': return Number(v.n) > 0 ? `{ size: ${Math.floor(Number(v.n))} }` : '';
    case '$unwind': return v.field ? (v.keep ? `{ path: ${ref(v.field)}, preserveNullAndEmptyArrays: true }` : ref(v.field)) : '';
    case '$lookup': return v.from && v.local && v.foreign ? block([`from: ${q(v.from)}`, `localField: ${q(v.local)}`, `foreignField: ${q(v.foreign)}`, `as: ${q(v.as || `${short(v.from)}Info`)}`]) : '';
    case '$count': return q(String(v.name || 'total').replace(/[$.]/g, '') || 'total');
    case '$sortByCount': return v.field ? ref(v.field) : '';
    case '$replaceRoot': return v.field ? `{ newRoot: ${ref(v.field)} }` : '';
    case '$addFields': case '$set': {
      if (!v.name || (!v.a && v.formula !== 'value')) return '';
      const a = ref(v.a || '');
      const number = /^-?\d+(\.\d+)?$/.test(String(v.b || ''));
      const b = v.b ? (number ? v.b : ref(v.b)) : '';
      const two = (name) => (b ? `{ $${name}: [${a}, ${b}] }` : '');
      const text = {
        multiply: two('multiply'), add: two('add'), subtract: two('subtract'), divide: two('divide'),
        concat: b ? `{ $concat: [{ $toString: ${a} }, " ", { $toString: ${number ? q(v.b) : b} }] }` : '', upper: `{ $toUpper: ${a} }`,
        year: dated(v.a, 'year', types), month: dated(v.a, 'month', types),
        value: !v.b ? '' : number || /^(true|false|null)$/.test(v.b) ? v.b : q(v.b),
      }[v.formula || 'multiply'];
      return text ? `{ ${key(v.name)}: ${text} }` : '';
    }
    default: return '';
  }
}

/** Ready questions: each asks for a field or two and adds the stages it needs. need: [[key, label, kind], …] */
export const RECIPES = [
  { id: 'count', icon: '🔢', name: 'Count per value', text: 'How many documents each value has', need: [['field', 'Count by', 'field']],
    stages: (v) => [['$group', block([`_id: ${ref(v.field)}`, 'count: { $sum: 1 }'])], ['$sort', '{ count: -1 }']] },
  { id: 'total', icon: 'Σ', name: 'Total per group', text: 'Add up a number for each value', need: [['field', 'For each', 'field'], ['number', 'Add up', 'num']],
    stages: (v) => [['$group', block([`_id: ${ref(v.field)}`, `total: { $sum: ${ref(v.number)} }`, 'count: { $sum: 1 }'])], ['$sort', '{ total: -1 }']] },
  { id: 'month', icon: '📅', name: 'Per month', text: 'How many documents in each month', need: [['field', 'Date field', 'date']],
    stages: (v, types) => [['$group', block([`_id: ${dated(v.field, 'month', types)}`, 'count: { $sum: 1 }'])], ['$sort', '{ _id: 1 }']] },
  { id: 'top', icon: '🏆', name: 'Top 10', text: 'The ten largest values', need: [['field', 'Largest', 'num']],
    stages: (v) => [['$sort', `{ ${key(v.field)}: -1 }`], ['$limit', '10']] },
  { id: 'latest', icon: '🕒', name: 'Latest first', text: 'Newest documents on top', need: [['field', 'Date field', 'date']],
    stages: (v) => [['$sort', `{ ${key(v.field)}: -1 }`], ['$limit', '50']] },
  { id: 'find', icon: '🔍', name: 'Find by value', text: 'Only documents with a certain value', need: [['field', 'Field', 'field'], ['value', 'Is', 'value']],
    stages: (v, types) => [['$match', buildStage('$match', { filters: [newFilter({ field: v.field, value: v.value })] }, types)]] },
  { id: 'list', icon: '📂', name: 'Open a list', text: 'One row for each item in a list', need: [['field', 'List', 'arr']],
    stages: (v) => [['$unwind', ref(v.field)]] },
  { id: 'join', icon: '🔗', name: 'Join a collection', text: 'Bring in data from another collection', need: [['field', 'This field', 'field'], ['from', 'Other collection', 'collection'], ['foreign', 'Its field', 'text']],
    stages: (v) => [['$lookup', buildStage('$lookup', { from: v.from, local: v.field, foreign: v.foreign })], ['$unwind', `{ path: ${q(`$${short(v.from)}Info`)}, preserveNullAndEmptyArrays: true }`]] },
];
