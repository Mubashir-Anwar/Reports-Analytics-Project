// The Code tab of an aggregation: Mongo Shell text → the stages of the pipeline, each with its text as it was typed
// (spaces and comments inside a stage stay). Nothing is run here: the text is only cut at its brackets.

const CLOSE = { '{': '}', '[': ']', '(': ')' };

/** Where the text at `i` (a quote or a comment) ends, or i when it is neither. */
function skip(text, i) {
  const c = text[i];
  if (c === '"' || c === "'" || c === '`') {
    let j = i + 1;
    while (j < text.length && text[j] !== c) j += text[j] === '\\' ? 2 : 1;
    return Math.min(j + 1, text.length);
  }
  if (c === '/' && text[i + 1] === '/') { const end = text.indexOf('\n', i); return end < 0 ? text.length : end; }
  if (c === '/' && text[i + 1] === '*') { const end = text.indexOf('*/', i + 2); return end < 0 ? text.length : end + 2; }
  return i;
}

const fail = (text, at, message) => { throw new Error(`Line ${text.slice(0, at).split('\n').length}: ${message}`); };

/** The index just after the bracket that closes the one at `start`. */
function closing(text, start) {
  const open = [];
  let i = start;
  while (i < text.length) {
    const past = skip(text, i);
    if (past !== i) { i = past; continue; }
    const c = text[i];
    if (CLOSE[c]) open.push([c, i]);
    else if (c === '}' || c === ']' || c === ')') {
      const last = open.pop();
      if (!last || CLOSE[last[0]] !== c) fail(text, i, `this ${c} does not match ${last ? `the ${last[0]} before it` : 'any bracket'}`);
      if (!open.length) return i + 1;
    }
    i += 1;
  }
  const [c, at] = open[open.length - 1] || ['[', start];
  return fail(text, at, `the ${c} opened here is never closed`);
}

/** The first place at or after `i` that is not a space or a comment. */
function solid(text, i) {
  let at = i;
  while (at < text.length) {
    if (/\s/.test(text[at])) at += 1;
    else if (text[at] === '/') { const past = skip(text, at); if (past === at) return at; at = past; } else return at;
  }
  return at;
}

const trimIndent = (body) => {
  const lines = body.split('\n');
  const pads = lines.slice(1).filter((l) => l.trim()).map((l) => /^ */.exec(l)[0].length);
  const cut = pads.length ? Math.min(...pads) : 0;
  // the closing bracket says how far the stage was indented; everything moves left by that much
  return [lines[0], ...lines.slice(1).map((l) => l.slice(Math.min(cut, /^ */.exec(l)[0].length)))].join('\n').trim();
};

/**
 * { collection, stages: [{ op, body }] } of `db.getCollection("X").aggregate([ … ])`, `db.X.aggregate([ … ])`, a plain
 * `[ … ]` or one `{ $match: … }`. Throws an Error that names the line.
 */
export function readPipeline(source) {
  const text = String(source || '').replace(/\r\n?/g, '\n').replace(/\t/g, '  ');
  let at = solid(text, 0);
  if (at >= text.length) return { collection: '', stages: [] };
  let collection = '';
  // a report query of the { "runCommand": { "aggregate": "X", "pipeline": [ … ] } } kind
  const command = /^\{\s*["']?(?:runCommand|aggregate)["']?\s*:/.test(text.slice(at)) && /["']?pipeline["']?\s*:\s*\[/.exec(text);
  if (command) {
    collection = /["']?aggregate["']?\s*:\s*["']([^"']+)["']/.exec(text)?.[1] || '';
    at = command.index + command[0].length - 1;
  }
  const head = /^db\s*(?:\.\s*getCollection\s*\(\s*(["'`])(.*?)\1\s*\)|\.\s*([\w$-]+(?:\.[\w$-]+)*?))\s*\.\s*aggregate\s*\(/.exec(text.slice(at));
  if (head) { collection = head[2] || head[3] || ''; at = solid(text, at + head[0].length); } else if (/^db\b/.test(text.slice(at))) {
    fail(text, at, /\.find(One)?\s*\(/.test(text) ? 'this is a find: paste its filter in the Documents tab, or write .aggregate([ … ])' : 'write db.getCollection("name").aggregate([ … ])');
  }
  let end;
  let inside;
  if (text[at] === '{') { end = closing(text, at); inside = [at, end]; } else if (text[at] === '[') { end = closing(text, at); inside = [at + 1, end - 1]; } else fail(text, Math.min(at, text.length), 'the pipeline starts with [ and its stages are { $operator: … }');
  const stages = [];
  let i = solid(text, inside[0]);
  while (i < inside[1]) {
    if (text[i] !== '{') fail(text, i, 'a stage is written { $operator: … }');
    const stop = closing(text, i);
    let k = solid(text, i + 1);
    const key = /^(?:(["'])(\$\w+)\1|(\$\w+))\s*:/.exec(text.slice(k));
    if (!key) fail(text, k, 'a stage starts with its operator, for example { $match: … }');
    k = solid(text, k + key[0].length);
    let bodyEnd = k;
    while (bodyEnd < stop - 1) {
      const past = skip(text, bodyEnd);
      if (past !== bodyEnd) { bodyEnd = past; continue; }
      if (CLOSE[text[bodyEnd]]) { bodyEnd = closing(text, bodyEnd); continue; }
      if (text[bodyEnd] === ',') break;
      bodyEnd += 1;
    }
    if (text[bodyEnd] === ',' && solid(text, bodyEnd + 1) < stop - 1) fail(text, bodyEnd, `one stage has one operator: close it with } before the next one (after ${key[2] || key[3]})`);
    const body = trimIndent(text.slice(k, bodyEnd));
    if (!body) fail(text, k, `${key[2] || key[3]} has nothing after the colon`);
    stages.push({ op: key[2] || key[3], body });
    i = solid(text, stop);
    if (i < inside[1]) {
      if (text[i] !== ',') fail(text, i, 'a comma is missing between two stages');
      i = solid(text, i + 1);
    }
  }
  return { collection, stages };
}
