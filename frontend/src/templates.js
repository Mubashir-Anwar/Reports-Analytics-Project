// Layout templates for a new design (like a classic report designer's New Report wizard templates).
// Each one returns a complete design; the user then changes everything on the canvas.
import { autoLayout, defaultElement, emptyBand, emptyDesign } from './designModel.js';

const A4 = { width: 595, height: 842 };
const A4_LANDSCAPE = { width: 842, height: 595 };
const MARGINS = { top: 30, right: 30, bottom: 30, left: 30 };

const text = (x, y, width, height, value, extra = {}) => ({ ...defaultElement('staticText', x, y), width, height, text: value, ...extra });
const field = (x, y, width, height, expression, extra = {}) => ({ ...defaultElement('textField', x, y), width, height, expression, stretch: false, ...extra });
const pageNumber = (usable) => field(usable - 160, 4, 160, 14, 'Page $V{PAGE_NUMBER} of $V{PAGE_COUNT}', { align: 'right', fontSize: 8, color: '#64748b' });

function base(size, sheetLayout = 'grid') {
  const design = emptyDesign();
  design.page = { ...size, margins: { ...MARGINS }, sheetLayout };
  return design;
}
const usableWidth = (design) => design.page.width - design.page.margins.left - design.page.margins.right;
const fullHeight = (design) => design.page.height - design.page.margins.top - design.page.margins.bottom;
const tokenFor = (columns, index, fallback) => (columns[index] ? `$F{${columns[index]}}` : fallback);

function blank(size) {
  const design = base(size);
  const w = usableWidth(design);
  design.bands.title = { height: 60, elements: [] };
  design.bands.detail = { height: 40, elements: [] };
  design.bands.pageFooter = { height: 24, elements: [pageNumber(w)] };
  return design;
}

/** One letter per record: letterhead, date, address from the first fields, body text, signature. */
function letter(columns, title) {
  const design = base(A4);
  const w = usableWidth(design);
  const h = fullHeight(design);
  const name = tokenFor(columns, 0, 'Customer name');
  const second = tokenFor(columns, 1, 'Address line');
  design.bands.detail = {
    height: h,
    elements: [
      { ...defaultElement('image', 0, 0), width: 130, height: 50 },
      text(w - 300, 4, 300, 22, title || 'Company name', { align: 'right', bold: true, fontSize: 14 }),
      text(w - 300, 26, 300, 14, 'Address · Phone · Email', { align: 'right', fontSize: 8, color: '#64748b' }),
      { ...defaultElement('line', 0, 62), width: w, height: 1, borderColor: '#94a3b8' },
      field(w - 200, 76, 200, 16, '$V{CURRENT_DATE}', { pattern: 'dd MMMM yyyy', align: 'right' }),
      field(0, 100, 320, 16, name, { bold: true }),
      field(0, 116, 320, 16, second),
      text(0, 150, w, 18, 'Subject: …', { bold: true, underline: true }),
      field(0, 182, w, 300, `Dear ${name},\n\nWrite the letter here. Text and fields can be mixed, e.g. ${second}. Long text wraps and the box grows (stretch with overflow).\n\nYours sincerely,`, { stretch: true, align: 'justified', fontSize: 11 }),
      { ...defaultElement('line', 0, h - 120), width: 180, height: 1 },
      text(0, h - 114, 220, 16, 'Authorised signatory', { bold: true }),
      text(0, h - 30, w, 14, 'This is a system generated letter.', { align: 'center', fontSize: 8, color: '#64748b' }),
      { ...defaultElement('break', 0, h - 2), width: w },
    ],
  };
  design.page.sheetLayout = 'grid';
  return design;
}

/** Label: value rows for every field, one block per record (classic "Columnar" / form report). */
function form(columns, title) {
  const design = base(A4);
  const w = usableWidth(design);
  const list = columns.length ? columns : ['Field1', 'Field2', 'Field3'];
  design.bands.title = { height: 44, elements: [text(0, 6, w, 28, title || 'Report', { bold: true, fontSize: 18 })] };
  design.bands.detail = {
    height: list.length * 18 + 18,
    elements: [
      ...list.flatMap((col, i) => [
        text(0, 4 + i * 18, 160, 16, col, { bold: true, color: '#334155', backColor: '#f1f5f9' }),
        field(164, 4 + i * 18, w - 164, 16, `$F{${col}}`, { stretch: true }),
      ]),
      { ...defaultElement('line', 0, list.length * 18 + 10), width: w, height: 1, borderColor: '#cbd5e1' },
    ],
  };
  design.bands.pageFooter = { height: 24, elements: [pageNumber(w)] };
  return design;
}

/** Landscape certificate with a border, one per record. */
function certificate(columns, title) {
  const design = base(A4_LANDSCAPE);
  const w = usableWidth(design);
  const h = fullHeight(design);
  design.bands.background = {
    height: h,
    elements: [
      { ...defaultElement('rectangle', 0, 0), width: w, height: h, backColor: null, borderColor: '#1e3a8a', borderWidth: 3 },
      { ...defaultElement('rectangle', 10, 10), width: w - 20, height: h - 20, backColor: null, borderColor: '#93c5fd', borderWidth: 1 },
    ],
  };
  design.bands.detail = {
    height: h,
    elements: [
      text(40, 60, w - 80, 40, title || 'Certificate of Achievement', { align: 'center', bold: true, fontSize: 30, color: '#1e3a8a', fontName: 'Serif' }),
      text(40, 140, w - 80, 20, 'This is to certify that', { align: 'center', fontSize: 14, italic: true }),
      field(40, 175, w - 80, 36, tokenFor(columns, 0, 'Name'), { align: 'center', bold: true, fontSize: 26, fontName: 'Serif' }),
      field(80, 230, w - 160, 60, `has successfully completed ${tokenFor(columns, 1, 'the programme')}.`, { align: 'center', fontSize: 14, stretch: true }),
      { ...defaultElement('line', 60, h - 90), width: 200, height: 1 },
      text(60, h - 84, 200, 16, 'Date', { align: 'center' }),
      field(60, h - 108, 200, 16, '$V{CURRENT_DATE}', { pattern: 'dd/MM/yyyy', align: 'center' }),
      { ...defaultElement('line', w - 260, h - 90), width: 200, height: 1 },
      text(w - 260, h - 84, 200, 16, 'Signature', { align: 'center' }),
      { ...defaultElement('break', 0, h - 2), width: w },
    ],
  };
  return design;
}

/* ---------- business layouts: invoice, challan, statement ---------- */

/** Which field plays which part in a layout (invoice number, amount…): a guess from the names, changed in the gallery. */
export const ROLES = {
  invoice: [
    ['number', 'Invoice number', /invoice|bill|voucher|order|challan|doc(ument)?_?no|^no$|number$|_no$/i, 'One invoice per value: a new page starts when it changes.'],
    ['customer', 'Customer', /customer|client|party|buyer|account_?name|^name$/i],
    ['date', 'Invoice date', /date/i],
    ['item', 'Item / description', /item|product|description|desc|service|particular|detail/i],
    ['qty', 'Quantity', /qty|quantity|units|pcs/i],
    ['rate', 'Rate / price', /rate|price/i],
    ['amount', 'Line amount', /amount|line_?total|value|net/i, 'Added up into the invoice total.'],
  ],
  statement: [
    ['account', 'Account', /account|acc_?no|customer|client|party|iban/i, 'One statement per value: a new page starts when it changes.'],
    ['date', 'Date', /date/i],
    ['description', 'Description', /description|narration|particular|remarks|detail|desc/i],
    ['amount', 'Amount (+ credit / − debit)', /amount|value|net/i, 'The running balance adds this up, row by row.'],
  ],
};

/** Guess a field for every role; each field is used once where possible. */
export function guessRoles(id, columns) {
  const used = new Set();
  const out = {};
  for (const [key, , pattern] of ROLES[id] || []) {
    const hit = columns.find((c) => !used.has(c) && pattern.test(c.split('.').pop()));
    out[key] = hit || '';
    if (hit) used.add(hit);
  }
  return out;
}

const PLACEHOLDER = { number: 'InvoiceNo', customer: 'Customer', date: 'InvoiceDate', item: 'Item', qty: 'Qty', rate: 'Rate', amount: 'Amount', account: 'Account', description: 'Description' };
const roleField = (roles, key) => roles?.[key] || PLACEHOLDER[key];
const GREY = '#64748b';
const HEAD = { bold: true, backColor: '#e2e8f0', fontSize: 9, vAlign: 'middle' };
const TOP_LINE = { top: 1, right: 0, bottom: 0, left: 0 };
const nameOr = (title, fallback) => (title && title !== 'New report' ? title : fallback);
const lefts = (cols) => cols.reduce((list, c, i) => [...list, i ? list[i - 1] + cols[i - 1][1] : 0], []);

/**
 * Helpers for a layout with field roles. A role the user left empty prints a grey "Qty?" placeholder text when the
 * report has fields (an unknown $F{…} would stop the report); without fields yet it stays $F{Qty} for later.
 */
function roleTools(id, columns, options) {
  const r = options.roles || guessRoles(id, columns);
  const known = (key) => Boolean(r[key]) || !columns.length;
  const value = (key, x, y, width, height, extra = {}) => (known(key)
    ? field(x, y, width, height, `$F{${roleField(r, key)}}`, extra)
    : text(x, y, width, height, `${PLACEHOLDER[key]}?`, { ...extra, italic: true, color: GREY, pattern: undefined }));
  return { r, known, value };
}

/** Header and footer go around each group when there is one, else once at the top (Title) and the end (Summary). */
function wrapInGroup(design, group, header, footer) {
  if (group) {
    design.bands.groupHeaders = { [group]: header };
    design.bands.groupFooters = { [group]: footer };
  } else {
    design.bands.title = header;
    design.bands.summary = { ...footer, elements: footer.elements.filter((el) => el.type !== 'break') };
  }
}

/** One invoice per invoice number: letterhead, bill-to, line items, total, signature; a new page for the next one. */
function invoice(columns, title, previous, options = {}) {
  const { r, known, value } = roleTools('invoice', columns, options);
  const design = base(A4);
  const w = usableWidth(design);
  const cols = [['#', 30, 'left'], ['Description', w - 280, 'left'], ['Qty', 60, 'right'], ['Rate', 90, 'right'], ['Amount', 100, 'right']];
  const xs = lefts(cols);
  const group = known('number') ? 'Invoice' : null;
  const reset = group ? { resetType: 'Group', resetGroup: group } : { resetType: 'Report', resetGroup: '' };
  design.groups = group ? [{ name: group, field: roleField(r, 'number') }] : [];
  design.variables = [
    { name: 'LineNo', calculation: 'Count', field: known('amount') ? roleField(r, 'amount') : columns[0] || 'Amount', ...reset },
    ...(known('amount') ? [{ name: 'InvoiceTotal', calculation: 'Sum', field: roleField(r, 'amount'), ...reset }] : []),
  ];
  const header = {
    height: 172,
    elements: [
      { ...defaultElement('image', 0, 0), width: 110, height: 46 },
      text(w - 300, 2, 300, 22, nameOr(title, 'Company name'), { align: 'right', bold: true, fontSize: 14 }),
      text(w - 300, 24, 300, 14, 'Address · Phone · NTN / Tax no.', { align: 'right', fontSize: 8, color: GREY }),
      { ...defaultElement('line', 0, 54), width: w, height: 1, borderColor: '#94a3b8' },
      text(0, 64, 200, 28, 'INVOICE', { bold: true, fontSize: 20, color: '#1e3a8a' }),
      text(w - 220, 66, 90, 16, 'Invoice no.', { color: GREY }),
      value('number', w - 130, 66, 130, 16, { bold: true, align: 'right' }),
      text(w - 220, 84, 90, 16, 'Date', { color: GREY }),
      r.date || !columns.length ? value('date', w - 130, 84, 130, 16, { pattern: 'dd/MM/yyyy', align: 'right' })
        : field(w - 130, 84, 130, 16, '$V{CURRENT_DATE}', { pattern: 'dd/MM/yyyy', align: 'right' }),
      text(0, 102, 200, 14, 'BILL TO', { fontSize: 8, bold: true, color: GREY }),
      value('customer', 0, 116, 300, 18, { bold: true, fontSize: 12 }),
      ...cols.map(([label, width, align], i) => text(xs[i], 150, width, 20, label, { ...HEAD, align })),
    ],
  };
  design.bands.detail = {
    height: 18,
    elements: [
      field(xs[0], 1, cols[0][1], 16, '$V{LineNo}', { fontSize: 9 }),
      value('item', xs[1], 1, cols[1][1], 16, { fontSize: 9, stretch: true }),
      value('qty', xs[2], 1, cols[2][1], 16, { fontSize: 9, align: 'right', pattern: '#,##0' }),
      value('rate', xs[3], 1, cols[3][1], 16, { fontSize: 9, align: 'right', pattern: '#,##0.00' }),
      value('amount', xs[4], 1, cols[4][1], 16, { fontSize: 9, align: 'right', pattern: '#,##0.00' }),
    ],
  };
  const total = { bold: true, fontSize: 11, align: 'right', pattern: '#,##0.00', vAlign: 'middle', backColor: '#f1f5f9' };
  const footer = {
    height: 120,
    elements: [
      { ...defaultElement('line', 0, 2), width: w, height: 1, borderColor: '#94a3b8' },
      text(w - 220, 8, 110, 20, 'Total', { bold: true, fontSize: 11, vAlign: 'middle' }),
      known('amount') ? field(w - 110, 8, 110, 20, '$V{InvoiceTotal}', total) : text(w - 110, 8, 110, 20, 'Total?', { ...total, italic: true, color: GREY, pattern: undefined }),
      text(0, 40, 280, 14, 'Thank you for your business.', { italic: true, color: GREY }),
      text(w - 180, 84, 180, 16, 'Authorised signature', { align: 'center', fontSize: 9, borders: TOP_LINE }),
      { ...defaultElement('break', 0, 118), width: w },
    ],
  };
  wrapInGroup(design, group, header, footer);
  design.bands.pageFooter = { height: 24, elements: [pageNumber(w)] };
  return design;
}

/** A fee challan / bank voucher: three copies side by side on a landscape page, one page per record. */
function challan(columns, title) {
  const design = base(A4_LANDSCAPE);
  const w = usableWidth(design);
  const h = fullHeight(design);
  const gap = 14;
  const cw = Math.floor((w - gap * 2) / 3);
  const list = (columns.length ? columns : ['ChallanNo', 'Name', 'RollNo', 'Class', 'DueDate', 'Amount']).slice(0, 8);
  const amount = list.find((c) => /amount|fee|total|payable/i.test(c)) || null;
  const rows = list.filter((c) => c !== amount);
  const copy = (x, label) => [
    { ...defaultElement('rectangle', x, 0), width: cw, height: h - 20, backColor: null, borderColor: '#334155', borderWidth: 1 },
    text(x, 8, cw, 18, nameOr(title, 'Institution / Bank name'), { align: 'center', bold: true, fontSize: 12 }),
    text(x, 26, cw, 12, 'Branch · Account no. 0000-0000000', { align: 'center', fontSize: 8, color: GREY }),
    text(x + 8, 44, cw - 16, 16, label, { align: 'center', bold: true, fontSize: 9, color: '#ffffff', backColor: '#334155', vAlign: 'middle' }),
    ...rows.flatMap((c, i) => [
      text(x + 8, 70 + i * 22, 90, 16, c.split('.').pop(), { fontSize: 8, color: GREY }),
      field(x + 100, 70 + i * 22, cw - 108, 16, `$F{${c}}`, { fontSize: 9, bold: true, borders: { top: 0, right: 0, bottom: 0.5, left: 0 }, ...(/date|time/i.test(c) ? { pattern: 'dd/MM/yyyy' } : {}) }),
    ]),
    text(x + 8, 80 + rows.length * 22, 90, 22, 'Amount', { bold: true, fontSize: 11, vAlign: 'middle' }),
    field(x + 100, 80 + rows.length * 22, cw - 108, 22, amount ? `$F{${amount}}` : '$F{Amount}', { bold: true, fontSize: 12, align: 'right', pattern: '#,##0.00', vAlign: 'middle', backColor: '#f1f5f9', borderWidth: 1, borderColor: '#334155' }),
    text(x + 8, h - 80, Math.floor(cw / 2) - 12, 14, 'Depositor', { align: 'center', fontSize: 8, borders: TOP_LINE }),
    text(x + Math.floor(cw / 2) + 4, h - 80, Math.floor(cw / 2) - 12, 14, 'Bank officer / stamp', { align: 'center', fontSize: 8, borders: TOP_LINE }),
    field(x + 8, h - 44, cw - 16, 12, '$V{CURRENT_DATE}', { fontSize: 7, color: GREY, pattern: "'Printed' dd/MM/yyyy" }),
  ];
  design.bands.detail = {
    height: h,
    elements: [...copy(0, 'BANK COPY'), ...copy(cw + gap, 'OFFICE COPY'), ...copy((cw + gap) * 2, 'CUSTOMER COPY'), { ...defaultElement('break', 0, h - 2), width: w }],
  };
  return design;
}

/** An account statement: one per account, the rows with a running balance, closing balance at the end. */
function statement(columns, title, previous, options = {}) {
  const { r, known, value } = roleTools('statement', columns, options);
  const design = base(A4);
  const w = usableWidth(design);
  const cols = [['Date', 90, 'left'], ['Description', w - 290, 'left'], ['Amount', 100, 'right'], ['Balance', 100, 'right']];
  const xs = lefts(cols);
  const money = '#,##0.00;(#,##0.00)';
  const group = known('account') ? 'Account' : null;
  design.groups = group ? [{ name: group, field: roleField(r, 'account') }] : [];
  design.variables = known('amount')
    ? [{ name: 'Balance', calculation: 'Sum', field: roleField(r, 'amount'), ...(group ? { resetType: 'Group', resetGroup: group } : { resetType: 'Report', resetGroup: '' }) }]
    : [];
  const balance = (x, y, width, height, extra) => (known('amount')
    ? field(x, y, width, height, '$V{Balance}', { ...extra, pattern: money })
    : text(x, y, width, height, 'Balance?', { ...extra, italic: true, color: GREY }));
  const header = {
    height: 118,
    elements: [
      text(0, 0, w - 200, 24, nameOr(title, 'Account statement'), { bold: true, fontSize: 16 }),
      field(w - 200, 4, 200, 14, '$V{CURRENT_DATE}', { align: 'right', fontSize: 8, color: GREY, pattern: "'Printed' dd/MM/yyyy" }),
      { ...defaultElement('rectangle', 0, 34), width: w, height: 52, backColor: '#f8fafc', borderColor: '#cbd5e1', borderWidth: 1 },
      text(10, 42, 100, 14, 'Account', { fontSize: 8, color: GREY }),
      value('account', 10, 56, Math.floor(w / 2), 20, { bold: true, fontSize: 13 }),
      ...cols.map(([label, width, align], i) => text(xs[i], 96, width, 20, label, { ...HEAD, align })),
    ],
  };
  design.bands.detail = {
    height: 18,
    elements: [
      value('date', xs[0], 1, cols[0][1], 16, { fontSize: 9, pattern: 'dd/MM/yyyy' }),
      value('description', xs[1], 1, cols[1][1], 16, { fontSize: 9, stretch: true }),
      value('amount', xs[2], 1, cols[2][1], 16, { fontSize: 9, align: 'right', pattern: money }),
      balance(xs[3], 1, cols[3][1], 16, { fontSize: 9, align: 'right', bold: true }),
    ],
  };
  const footer = {
    height: 44,
    elements: [
      { ...defaultElement('line', 0, 2), width: w, height: 1, borderColor: '#94a3b8' },
      text(xs[2] - 120, 8, 220, 20, 'Closing balance', { bold: true, align: 'right', vAlign: 'middle' }),
      balance(xs[3], 8, cols[3][1], 20, { bold: true, align: 'right', vAlign: 'middle', backColor: '#f1f5f9' }),
      { ...defaultElement('break', 0, 42), width: w },
    ],
  };
  wrapInGroup(design, group, header, footer);
  design.bands.pageFooter = { height: 24, elements: [pageNumber(w)] };
  return design;
}

/* ---------- more layouts: salary slip, purchase order, offer letter, ID card, report card, summary ---------- */

/** The field whose name matches, as $F{…}; else a placeholder the user changes on the canvas. */
const guess = (columns, pattern, fallback) => {
  const found = columns.find((c) => pattern.test(c.split('.').pop()));
  return found ? `$F{${found}}` : fallback;
};
const guessName = (columns, pattern) => columns.find((c) => pattern.test(c.split('.').pop())) || null;
const BOX = { backColor: '#f8fafc', borderColor: '#cbd5e1', borderWidth: 1 };
const labelRow = (x, y, labelWidth, width, label, expression, extra = {}) => [
  text(x, y, labelWidth, 16, label, { fontSize: 9, color: GREY, vAlign: 'middle' }),
  field(x + labelWidth, y, width - labelWidth, 16, expression, { fontSize: 10, bold: true, vAlign: 'middle', ...extra }),
];

/** A monthly pay slip, one per employee: who, the month, earnings and deductions side by side, net pay. */
function salarySlip(columns, title) {
  const design = base(A4);
  const w = usableWidth(design);
  const half = Math.floor((w - 20) / 2);
  const money = { align: 'right', pattern: '#,##0.00' };
  const earn = [['Basic salary', guess(columns, /basic/i, '0')], ['House rent', guess(columns, /house|rent|hra/i, '0')],
    ['Medical', guess(columns, /medical/i, '0')], ['Conveyance', guess(columns, /convey|transport|travel/i, '0')], ['Bonus / overtime', guess(columns, /bonus|overtime|ot$/i, '0')]];
  const deduct = [['Income tax', guess(columns, /tax/i, '0')], ['Provident fund', guess(columns, /provident|pf$/i, '0')],
    ['EOBI / social security', guess(columns, /eobi|social/i, '0')], ['Loan / advance', guess(columns, /loan|advance/i, '0')], ['Other', guess(columns, /deduct|other/i, '0')]];
  const top = 150;
  design.bands.detail = {
    height: fullHeight(design),
    elements: [
      { ...defaultElement('image', 0, 0), width: 110, height: 46 },
      text(w - 320, 2, 320, 22, nameOr(title, 'Company name'), { align: 'right', bold: true, fontSize: 14 }),
      text(w - 320, 24, 320, 14, 'Address · Phone · Email', { align: 'right', fontSize: 8, color: GREY }),
      { ...defaultElement('rectangle', 0, 56), width: w, height: 26, backColor: '#0f172a', borderWidth: 0 },
      text(10, 61, w - 20, 16, 'SALARY SLIP', { bold: true, fontSize: 12, color: '#ffffff', vAlign: 'middle' }),
      field(w - 200, 61, 190, 16, guess(columns, /month|period/i, '$V{CURRENT_DATE}'), { align: 'right', color: '#ffffff', pattern: 'MMMM yyyy', vAlign: 'middle' }),
      ...labelRow(0, 92, 90, half, 'Employee', guess(columns, /name|employee/i, 'Employee name')),
      ...labelRow(0, 110, 90, half, 'Employee ID', guess(columns, /^(emp|employee)?_?(id|no|code)$/i, 'E-0001')),
      ...labelRow(half + 20, 92, 90, half, 'Designation', guess(columns, /designation|title|grade/i, 'Designation')),
      ...labelRow(half + 20, 110, 90, half, 'Department', guess(columns, /department|dept|branch/i, 'Department')),
      text(0, top, half, 20, 'EARNINGS', { ...HEAD }),
      text(half + 20, top, half, 20, 'DEDUCTIONS', { ...HEAD }),
      ...earn.flatMap(([label, expr], i) => [text(4, top + 26 + i * 20, half - 110, 16, label, { fontSize: 9 }), field(half - 104, top + 26 + i * 20, 100, 16, expr, { fontSize: 9, ...money })]),
      ...deduct.flatMap(([label, expr], i) => [text(half + 24, top + 26 + i * 20, half - 110, 16, label, { fontSize: 9 }), field(w - 104, top + 26 + i * 20, 100, 16, expr, { fontSize: 9, ...money })]),
      { ...defaultElement('rectangle', 0, top + 140), width: w, height: 34, ...BOX },
      text(12, top + 148, 200, 18, 'NET PAY', { bold: true, fontSize: 13, vAlign: 'middle' }),
      field(w - 212, top + 148, 200, 18, guess(columns, /net/i, '0'), { bold: true, fontSize: 14, vAlign: 'middle', ...money }),
      text(0, top + 190, w, 14, 'This is a computer generated slip and needs no signature.', { fontSize: 8, color: GREY, italic: true }),
      text(w - 180, top + 250, 180, 16, 'Accounts department', { align: 'center', fontSize: 9, borders: TOP_LINE }),
      { ...defaultElement('break', 0, fullHeight(design) - 2), width: w },
    ],
  };
  return design;
}

/** A purchase order: buyer and vendor, the items, the total; grouped by PO number when there is one. */
function purchaseOrder(columns, title) {
  const design = base(A4);
  const w = usableWidth(design);
  const cols = [['Item', w - 290, 'left'], ['Qty', 70, 'right'], ['Unit price', 100, 'right'], ['Amount', 120, 'right']];
  const xs = lefts(cols);
  const po = guessName(columns, /^(po|order)_?(no|number|id)?$/i);
  const amount = guessName(columns, /amount|total|value/i);
  design.groups = po ? [{ name: 'PO', field: po }] : [];
  design.variables = amount ? [{ name: 'PoTotal', calculation: 'Sum', field: amount, ...(po ? { resetType: 'Group', resetGroup: 'PO' } : { resetType: 'Report', resetGroup: '' }) }] : [];
  const header = {
    height: 176,
    elements: [
      text(0, 0, 260, 30, 'PURCHASE ORDER', { bold: true, fontSize: 20, color: '#0f172a' }),
      text(w - 300, 2, 300, 20, nameOr(title, 'Your company'), { align: 'right', bold: true, fontSize: 13 }),
      text(w - 300, 22, 300, 14, 'Address · Phone · Tax no.', { align: 'right', fontSize: 8, color: GREY }),
      ...labelRow(0, 44, 80, 260, 'PO number', po ? `$F{${po}}` : 'PO-0001'),
      ...labelRow(0, 62, 80, 260, 'Date', guess(columns, /date/i, '$V{CURRENT_DATE}'), { pattern: 'dd/MM/yyyy' }),
      { ...defaultElement('rectangle', 0, 88), width: Math.floor(w / 2) - 8, height: 58, ...BOX },
      text(8, 92, 200, 12, 'VENDOR', { fontSize: 8, bold: true, color: GREY }),
      field(8, 106, Math.floor(w / 2) - 24, 16, guess(columns, /vendor|supplier/i, 'Vendor name'), { bold: true }),
      { ...defaultElement('rectangle', Math.floor(w / 2) + 8, 88), width: Math.floor(w / 2) - 8, height: 58, ...BOX },
      text(Math.floor(w / 2) + 16, 92, 200, 12, 'SHIP TO', { fontSize: 8, bold: true, color: GREY }),
      text(Math.floor(w / 2) + 16, 106, Math.floor(w / 2) - 24, 30, 'Warehouse / delivery address', { fontSize: 9 }),
      ...cols.map(([label, width, align], i) => text(xs[i], 154, width, 20, label, { ...HEAD, align })),
    ],
  };
  design.bands.detail = {
    height: 18,
    elements: [
      field(xs[0], 1, cols[0][1], 16, guess(columns, /item|product|description/i, 'Item'), { fontSize: 9, stretch: true }),
      field(xs[1], 1, cols[1][1], 16, guess(columns, /qty|quantity/i, '0'), { fontSize: 9, align: 'right', pattern: '#,##0' }),
      field(xs[2], 1, cols[2][1], 16, guess(columns, /price|rate/i, '0'), { fontSize: 9, align: 'right', pattern: '#,##0.00' }),
      field(xs[3], 1, cols[3][1], 16, amount ? `$F{${amount}}` : '0', { fontSize: 9, align: 'right', pattern: '#,##0.00' }),
    ],
  };
  const footer = {
    height: 120,
    elements: [
      { ...defaultElement('line', 0, 2), width: w, height: 1, borderColor: '#94a3b8' },
      text(w - 240, 8, 120, 20, 'Total', { bold: true, fontSize: 11, vAlign: 'middle', align: 'right' }),
      amount ? field(w - 120, 8, 120, 20, '$V{PoTotal}', { bold: true, fontSize: 11, align: 'right', pattern: '#,##0.00', vAlign: 'middle', backColor: '#f1f5f9' })
        : text(w - 120, 8, 120, 20, 'Total?', { italic: true, color: GREY, align: 'right' }),
      text(0, 44, w - 260, 40, 'Terms: delivery within 14 days; payment 30 days after the goods and invoice are received.', { fontSize: 8, color: GREY }),
      text(0, 96, 180, 16, 'Prepared by', { align: 'center', fontSize: 9, borders: TOP_LINE }),
      text(w - 180, 96, 180, 16, 'Approved by', { align: 'center', fontSize: 9, borders: TOP_LINE }),
      { ...defaultElement('break', 0, 118), width: w },
    ],
  };
  wrapInGroup(design, po ? 'PO' : null, header, footer);
  design.bands.pageFooter = { height: 24, elements: [pageNumber(w)] };
  return design;
}

/** An offer / sanction letter (a bank's financing offer, a job offer): letterhead, a big title, the facts of the
 *  offer as "label : value" rows (highlighted so they stand out), then the letter text. One letter per record. */
function offerLetter(columns, title) {
  const design = base(A4);
  const w = usableWidth(design);
  const h = fullHeight(design);
  const list = (columns.length ? columns : ['Date', 'ApplicationNo', 'ApplicantName', 'CNIC', 'Address', 'Amount']).slice(0, 9);
  const mark = { backColor: '#fef08a' };
  const name = guess(columns, /name/i, 'Applicant name');
  const rowsTop = 92;
  const rowsEnd = rowsTop + list.length * 20;
  design.bands.detail = {
    height: h,
    elements: [
      { ...defaultElement('image', 0, 0), width: 70, height: 50 },
      text(w - 260, 18, 260, 20, nameOr(title, 'Company Ltd.'), { align: 'right', bold: true, fontSize: 14 }),
      { ...defaultElement('line', 0, 56), width: w, height: 1, borderColor: '#0f172a', borderWidth: 1.5 },
      text(0, 64, w, 22, 'OFFER LETTER', { bold: true, fontSize: 16 }),
      ...list.flatMap((c, i) => [
        text(0, rowsTop + i * 20, 170, 18, `${c.split('.').pop().replace(/([a-z])([A-Z])/g, '$1 $2')}:`, { bold: true, fontSize: 11, vAlign: 'middle', ...mark }),
        field(176, rowsTop + i * 20, w - 176, 18, `$F{${c}}`, { bold: true, fontSize: 11, vAlign: 'middle', ...(/date/i.test(c) ? { pattern: 'dd-MMM-yyyy' } : {}), ...(/amount|limit|loan/i.test(c) ? { pattern: '#,##0' } : {}) }),
      ]),
      field(0, rowsEnd + 18, w, 18, `"Dear " + ${name.startsWith('$F{') ? name : JSON.stringify(name)} + ","`, { bold: true, fontSize: 11 }),
      field(0, rowsEnd + 46, w, 120, 'We are pleased to inform you that your application has been processed and, subject to further pre-requisites and the execution of a legally binding contract between us, we are able to offer you the amount above.\n\nThis offer is valid for sixty (60) days from the date of this letter. It is non-binding and subject to revision at our sole discretion.', { stretch: true, align: 'justified', fontSize: 11 }),
      { ...defaultElement('line', 0, h - 110), width: 180, height: 1 },
      text(0, h - 104, 220, 16, 'Authorised signatory', { bold: true }),
      { ...defaultElement('line', w - 180, h - 110), width: 180, height: 1 },
      text(w - 180, h - 104, 180, 16, 'Accepted by the applicant', { bold: true, align: 'right' }),
      { ...defaultElement('break', 0, h - 2), width: w },
    ],
  };
  return design;
}

/** An ID / membership card (credit-card size, 85.6 × 54 mm), one card per record. */
function idCard(columns, title) {
  const design = emptyDesign();
  design.page = { width: 243, height: 153, margins: { top: 0, right: 0, bottom: 0, left: 0 }, sheetLayout: 'grid' };
  const w = 243; const h = 153;
  design.bands.detail = {
    height: h,
    elements: [
      { ...defaultElement('rectangle', 0, 0), width: w, height: h, backColor: '#ffffff', borderColor: '#0f172a', borderWidth: 1 },
      { ...defaultElement('rectangle', 0, 0), width: w, height: 34, backColor: '#0f172a', borderWidth: 0 },
      text(10, 8, w - 20, 18, nameOr(title, 'Company name'), { bold: true, fontSize: 11, color: '#ffffff', vAlign: 'middle' }),
      { ...defaultElement('image', 10, 44), width: 62, height: 76 },
      field(82, 44, w - 92, 18, guess(columns, /name/i, 'Full name'), { bold: true, fontSize: 11 }),
      field(82, 62, w - 92, 14, guess(columns, /designation|title|role|class/i, 'Designation'), { fontSize: 8, color: GREY }),
      text(82, 82, 40, 12, 'ID', { fontSize: 7, color: GREY }),
      field(122, 82, w - 132, 12, guess(columns, /^(id|code|no|number|emp_?id|roll_?no)$/i, '0001'), { fontSize: 8, bold: true }),
      text(82, 96, 40, 12, 'Valid till', { fontSize: 7, color: GREY }),
      field(122, 96, w - 132, 12, guess(columns, /valid|expir/i, '31/12/2027'), { fontSize: 8, bold: true, pattern: 'dd/MM/yyyy' }),
      { ...defaultElement('barcode', w - 46, h - 44), width: 36, height: 36, barcodeType: 'qr', expression: guess(columns, /^(id|code|no|number)$/i, '"0001"'), showText: false },
      { ...defaultElement('rectangle', 0, h - 8), width: w, height: 8, backColor: '#3355ff', borderWidth: 0 },
      { ...defaultElement('break', 0, h - 1), width: w },
    ],
  };
  return design;
}

/** A school report card: one per student (grouped), a row per subject with marks, then the total and percentage. */
function reportCard(columns, title) {
  const design = base(A4);
  const w = usableWidth(design);
  const student = guessName(columns, /^(student|name|student_?name|roll_?no)$/i) || guessName(columns, /name|student/i);
  const marks = guessName(columns, /marks|obtained|score/i);
  const total = guessName(columns, /total|max/i);
  const cols = [['Subject', w - 300, 'left'], ['Total marks', 100, 'right'], ['Obtained', 100, 'right'], ['Grade', 100, 'center']];
  const xs = lefts(cols);
  const reset = student ? { resetType: 'Group', resetGroup: 'Student' } : { resetType: 'Report', resetGroup: '' };
  design.groups = student ? [{ name: 'Student', field: student }] : [];
  design.variables = [
    ...(marks ? [{ name: 'Obtained', calculation: 'Sum', field: marks, ...reset }] : []),
    ...(total ? [{ name: 'OutOf', calculation: 'Sum', field: total, ...reset }] : []),
  ];
  const header = {
    height: 150,
    elements: [
      text(0, 0, w, 24, nameOr(title, 'School name'), { align: 'center', bold: true, fontSize: 16 }),
      text(0, 26, w, 16, 'PROGRESS REPORT', { align: 'center', bold: true, fontSize: 11, color: GREY }),
      { ...defaultElement('rectangle', 0, 54), width: w, height: 52, ...BOX },
      ...labelRow(10, 60, 70, Math.floor(w / 2) - 10, 'Student', student ? `$F{${student}}` : 'Student name'),
      ...labelRow(10, 80, 70, Math.floor(w / 2) - 10, 'Class', guess(columns, /class|grade_?level|section/i, 'Class')),
      ...labelRow(Math.floor(w / 2) + 10, 60, 70, Math.floor(w / 2) - 20, 'Roll no.', guess(columns, /roll/i, '0001')),
      ...labelRow(Math.floor(w / 2) + 10, 80, 70, Math.floor(w / 2) - 20, 'Term', guess(columns, /term|session|exam/i, 'Final term')),
      ...cols.map(([label, width, align], i) => text(xs[i], 124, width, 20, label, { ...HEAD, align })),
    ],
  };
  design.bands.detail = {
    height: 18,
    elements: [
      field(xs[0], 1, cols[0][1], 16, guess(columns, /subject|course/i, 'Subject'), { fontSize: 10 }),
      field(xs[1], 1, cols[1][1], 16, total ? `$F{${total}}` : '100', { fontSize: 10, align: 'right' }),
      field(xs[2], 1, cols[2][1], 16, marks ? `$F{${marks}}` : '0', { fontSize: 10, align: 'right', bold: true }),
      field(xs[3], 1, cols[3][1], 16, guess(columns, /grade/i, '-'), { fontSize: 10, align: 'center' }),
    ],
  };
  const footer = {
    height: 120,
    elements: [
      { ...defaultElement('line', 0, 2), width: w, height: 1, borderColor: '#94a3b8' },
      text(xs[0], 8, cols[0][1], 20, 'Total', { bold: true, vAlign: 'middle' }),
      total ? field(xs[1], 8, cols[1][1], 20, '$V{OutOf}', { bold: true, align: 'right', vAlign: 'middle' }) : text(xs[1], 8, cols[1][1], 20, ''),
      marks ? field(xs[2], 8, cols[2][1], 20, '$V{Obtained}', { bold: true, align: 'right', vAlign: 'middle', backColor: '#f1f5f9' }) : text(xs[2], 8, cols[2][1], 20, ''),
      marks && total ? field(xs[3], 8, cols[3][1], 20, '$V{Obtained} * 100 / $V{OutOf}', { bold: true, align: 'center', pattern: "0.0'%'", vAlign: 'middle' }) : text(xs[3], 8, cols[3][1], 20, ''),
      text(0, 84, 160, 16, 'Class teacher', { align: 'center', fontSize: 9, borders: TOP_LINE }),
      text(w - 160, 84, 160, 16, 'Principal', { align: 'center', fontSize: 9, borders: TOP_LINE }),
      { ...defaultElement('break', 0, 118), width: w },
    ],
  };
  wrapInGroup(design, student ? 'Student' : null, header, footer);
  return design;
}

/** A one-page summary: big numbers (records, total, average) on top, a chart, then the rows. */
function summaryPage(columns, title) {
  const design = base(A4, 'mixed');
  const w = usableWidth(design);
  const list = (columns.length ? columns : ['Category', 'Amount']).slice(0, 5);
  const amount = guessName(columns, /amount|total|sales|revenue|value|qty/i);
  const category = guessName(columns, /category|type|region|branch|segment|name/i) || list[0];
  design.variables = amount ? [{ name: 'Total', calculation: 'Sum', field: amount, resetType: 'Report', resetGroup: '' },
    { name: 'Average', calculation: 'Average', field: amount, resetType: 'Report', resetGroup: '' }] : [];
  const kw = Math.floor((w - 24) / 3);
  const kpi = (i, label, expression, pattern) => [
    { ...defaultElement('rectangle', i * (kw + 12), 52), width: kw, height: 62, backColor: i === 0 ? '#0f172a' : '#f8fafc', borderColor: '#0f172a', borderWidth: 1 },
    text(i * (kw + 12) + 10, 58, kw - 20, 14, label, { fontSize: 8, bold: true, color: i === 0 ? '#cbd5e1' : GREY }),
    field(i * (kw + 12) + 10, 74, kw - 20, 32, expression, { fontSize: 22, bold: true, pattern, color: i === 0 ? '#ffffff' : '#0f172a', evaluationTime: 'Report' }),
  ];
  const cw = Math.floor(w / list.length);
  design.bands.title = {
    height: 330,
    elements: [
      text(0, 0, w - 160, 30, nameOr(title, 'Summary'), { bold: true, fontSize: 20 }),
      field(w - 160, 8, 160, 14, '$V{CURRENT_DATE}', { align: 'right', fontSize: 8, color: GREY, pattern: "'As of' dd MMM yyyy" }),
      ...kpi(0, 'RECORDS', '$V{REPORT_COUNT}', '#,##0'),
      ...kpi(1, 'TOTAL', amount ? '$V{Total}' : '0', '#,##0'),
      ...kpi(2, 'AVERAGE', amount ? '$V{Average}' : '0', '#,##0.0'),
      { ...defaultElement('chart', 0, 130), width: w, height: 170, chartType: 'bar', categoryField: category || '', valueField: amount || '', aggregate: 'Sum', title: '' },
      ...list.map((c, i) => text(i * cw, 308, cw, 20, c.split('.').pop(), { ...HEAD, align: i ? 'right' : 'left' })),
    ],
  };
  design.bands.detail = {
    height: 18,
    elements: list.map((c, i) => field(i * cw, 1, cw, 16, `$F{${c}}`, { fontSize: 9, align: i ? 'right' : 'left' })),
  };
  design.bands.pageFooter = { height: 24, elements: [pageNumber(w)] };
  return design;
}

export const TEMPLATES = [
  { id: 'blank', name: 'Blank A4', text: 'An empty portrait page with Title, Detail and Page Footer. Design everything yourself.', needsFields: false, build: () => blank(A4) },
  { id: 'blank-landscape', name: 'Blank A4 landscape', text: 'An empty landscape page.', needsFields: false, build: () => blank(A4_LANDSCAPE) },
  { id: 'letter', name: 'Letter', text: 'Letterhead with logo, date, address, body text and signature. One letter per record (e.g. acceptance letters).', needsFields: false, build: letter },
  { id: 'table', name: 'Table report', text: 'Column headings and one row per record, from the fields (the old “Auto layout”).', needsFields: true, build: (columns, title, previous, options) => autoLayout(columns, Object.fromEntries(Object.entries(previous?.fieldFormats || {}).filter(([, f]) => f.label).map(([k, f]) => [k, f.label])), title, previous, options), hasOptions: true },
  { id: 'form', name: 'Form (label : value)', text: 'Every field as “label : value”, one block per record — for detail sheets and profiles.', needsFields: false, build: form },
  { id: 'invoice', name: 'Invoice', text: 'Letterhead, bill-to, line items and the total — one invoice per page, by invoice number.', needsFields: false, build: invoice, hasRoles: true },
  { id: 'challan', name: 'Fee challan / voucher', text: 'Bank, office and customer copy side by side on one landscape page — one per record.', needsFields: false, build: challan },
  { id: 'statement', name: 'Account statement', text: 'One statement per account: every entry with a running balance and the closing balance.', needsFields: false, build: statement, hasRoles: true },
  { id: 'certificate', name: 'Certificate / image page', text: 'Landscape page with a border in the Background band and big centered text. One per record.', needsFields: false, build: certificate },
  { id: 'offer', name: 'Offer letter', text: 'A bank or job offer: big title, the facts as highlighted “label : value” rows, then the letter. One per record.', needsFields: false, build: offerLetter },
  { id: 'salary', name: 'Salary slip', text: 'Employee, month, earnings and deductions side by side, net pay. One slip per employee.', needsFields: false, build: salarySlip },
  { id: 'po', name: 'Purchase order', text: 'Vendor, ship-to, items and the total — one order per PO number.', needsFields: false, build: purchaseOrder },
  { id: 'idcard', name: 'ID card', text: 'Credit-card size with photo, name, ID, valid-till date and a QR code. One card per record.', needsFields: false, build: idCard },
  { id: 'reportcard', name: 'Report card', text: 'One per student: a row per subject, total and percentage, signatures.', needsFields: false, build: reportCard },
  { id: 'summary', name: 'Summary with KPIs', text: 'Big numbers (records, total, average), a bar chart, then the rows.', needsFields: false, build: summaryPage },
];

/** Groups of the gallery, in order. */
export const TEMPLATE_GROUPS = [
  ['Start', ['blank', 'blank-landscape', 'table', 'form', 'summary']],
  ['Letters', ['letter', 'offer', 'certificate']],
  ['Business', ['invoice', 'po', 'statement', 'challan', 'salary']],
  ['People', ['idcard', 'reportcard']],
];

export function applyTemplate(id, columns, title, previous, options) {
  const template = TEMPLATES.find((t) => t.id === id);
  const design = template.build(columns, title, previous, options);
  // keep the report's own groups, variables, calculated fields and sort when they still fit the fields
  return {
    ...design,
    calculatedFields: previous.calculatedFields || [],
    functions: previous.functions || [],
    ...(previous.fieldFormats ? { fieldFormats: previous.fieldFormats } : {}),
    // the template's own variables (e.g. the invoice total) first, then the report's ones that still fit
    // (a variable that resets on a group the new layout does not have is dropped: it would stop the report)
    variables: [...(design.variables || []), ...(previous.variables || []).filter((v) => (!v.field || columns.includes(v.field))
      && !(design.variables || []).some((t) => t.name === v.name)
      && (v.resetType !== 'Group' || (design.groups || []).some((g) => g.name === v.resetGroup)))],
    sort: previous.sort || [],
    filterExpression: previous.filterExpression || '',
    bands: { ...design.bands, groupHeaders: design.bands.groupHeaders || {}, groupFooters: design.bands.groupFooters || {} },
    groups: design.groups || [],
  };
}

export { emptyBand };
