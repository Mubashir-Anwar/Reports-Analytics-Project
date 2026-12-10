// A dashboard: tiles on a 12-column grid. View mode: slicers and clicks on a chart filter the other visuals.
// Edit mode: add visuals, drag a tile by its title to move it, drag its corner to resize, and set its fields.
// `source` says where the dashboard and its data come from (/analytics, or the Report Server's read-only viewer);
// `actions` are extra buttons for the header (Download, Back, …).
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { drillFromHash } from './links.js';
import { bi, newTileId, tileQuery, tileReady } from './api.js';
import FilterPane, { keepPane, paneFilters, readPane } from './FilterPane.jsx';
import Visual from './Visual.jsx';
import { DataAge, PathChooser, TileInfo } from './MultiSource.jsx';
import VisualEditor, { EditTabs, TypeIcon, VISUAL_TYPES } from './VisualEditor.jsx';
import { useLook } from '../shared/ThemeMenu.jsx';
import { PaletteContext, TextContext, ThemeTab, paletteOf, textOf, themeStyle } from './DashTheme.jsx';
import FormatPane from './FormatPane.jsx';
import { fontCss, usesOwnFont } from './dashFonts.js';
import { useFonts } from '../fontStore.js';
import { useShortcuts } from '../shared/shortcuts.jsx';

const ROW = 64;          // px per grid row
const GAP = 12;
const FULL_BAR = 54;     // px the bar on top takes in full screen
const typing = (el) => el instanceof Element && el.closest('input, textarea, select, [contenteditable="true"], .cm-editor') !== null;

function blankTile(type, y, dataset) {
  const size = { kpi: [3, 2], slicer: [3, 5], table: [6, 5], map: [8, 7], ml: [6, 7] }[type] || [6, 5];
  return { id: newTileId(), type, title: '', x: 0, y, w: size[0], h: size[1], dataset: dataset || '', groupBy: [], values: [], filters: [],
    sort: [], limit: null, detail: false, columns: [], options: {} };
}

/** Undo and redo of a dashboard being edited. Changes within a moment of each other (typing, dragging) are one step;
 *  adding or removing a visual is always a step of its own. */
function useHistory(draft, setDraft) {
  const past = useRef([]);
  const future = useRef([]);
  const last = useRef(null);
  const at = useRef(0);
  const [, shown] = useState('');
  const count = () => shown(`${past.current.length}/${future.current.length}`);
  useEffect(() => {
    const before = last.current;
    last.current = draft;
    if (draft === before) return;
    if (!draft || !before) { past.current = []; future.current = []; at.current = 0; count(); return; }
    const sameStep = Date.now() - at.current < 600 && draft.tiles.length === before.tiles.length;
    if (!sameStep) past.current = [...past.current.slice(-99), before];
    at.current = Date.now();
    future.current = [];
    count();
  }, [draft]);
  const step = (from, to) => {
    if (!last.current || !from.current.length) return;
    const next = from.current[from.current.length - 1];
    from.current = from.current.slice(0, -1);
    to.current = [...to.current, last.current];
    last.current = next;                    // so the effect above does not take this for a new change
    at.current = 0;
    setDraft(next);
    count();
  };
  return { undo: () => step(past, future), redo: () => step(future, past), canUndo: past.current.length > 0, canRedo: future.current.length > 0 };
}

const sameValue = (a, b) => a === b || (a == null && b == null);

export default function Dashboard({ dashboardId, drill = '', datasets = [], relationships = [], notify, onSaved, onDeleted, source = bi, actions = null, refreshSeconds = null, embedded = false }) {
  const [drilled, setDrilled] = useState(() => drillFromHash(drill)); // filters a link of another dashboard opened this one with
  const [saved, setSaved] = useState(null);
  const [draft, setDraft] = useState(null);           // the dashboard being edited (null = view mode)
  const history = useHistory(draft, setDraft);
  const [ribbonSlot, setRibbonSlot] = useState(null); // the Format tab of the Analytics ribbon: an element to draw in
  const [selected, setSelected] = useState(null);     // tile id whose settings are open
  const [editTab, setEditTab] = useState('build');    // the edit pane's tab: build | format | theme
  const theme = (draft || saved)?.theme || {};
  const gap = theme.gap || GAP;
  useFonts(usesOwnFont(theme, (draft || saved)?.tiles));
  useLook();                                          // drawn again when the look changes
  const dark = document.documentElement.dataset.theme === 'dark';
  const words = useMemo(() => textOf(theme, dark), [theme.font, theme.text, theme.textSize, theme.tileBackground, dark]); // eslint-disable-line react-hooks/exhaustive-deps
  const palette = useMemo(() => paletteOf(theme), [theme.palette, theme.colors]); // eslint-disable-line react-hooks/exhaustive-deps
  const [themeOnly, setThemeOnly] = useState(false);  // the pane open on Theme with no visual chosen
  const [results, setResults] = useState({});
  const [picks, setPicks] = useState({});             // tileId → the value clicked in that visual
  const [slicers, setSlicers] = useState({});         // tileId → values chosen in that slicer
  const [hover, setHover] = useState(null);           // { tile, value }: the category under the mouse filters the others
  const [hoverOn, setHoverOn] = useState(() => { try { return localStorage.getItem('dash-hover-filter') !== 'off'; } catch { return true; } });
  const hoverTimer = useRef(0);
  const [pane, setPaneItems] = useState(() => readPane(dashboardId));   // the Filters pane (FilterPane.jsx)
  const [paneOpen, setPaneOpen] = useState(() => readPane(dashboardId).length > 0);
  const cache = useRef(new Map());                     // filters + visuals → answers (hover goes back and forth)
  const [busy, setBusy] = useState(false);
  const grid = useRef(null);
  const asked = useRef(0);
  const commands = useRef({});                         // what the Analytics ribbon can ask for (see below)
  const refreshKey = `dash-refresh-${dashboardId}`;
  const [ownRefresh, setOwnRefresh] = useState(() => { try { return Number(localStorage.getItem(refreshKey)) || 0; } catch { return 0; } });
  const everySeconds = refreshSeconds ?? ownRefresh;
  const [loadedAt, setLoadedAt] = useState(null);
  const [pendingAdd, setPendingAdd] = useState(null);  // a visual the ribbon added before editing had started
  // Full screen: the browser's own full screen of this dashboard (or the whole window when the browser says no).
  // The rows grow or shrink so the whole dashboard fits the screen ("Fit"), or keep their size and scroll.
  const shell = useRef(null);
  const [full, setFull] = useState(false);           // false | 'screen' | 'window'
  const [fit, setFit] = useState(true);
  const [screenH, setScreenH] = useState(() => window.innerHeight);
  const [idle, setIdle] = useState(false);
  useShortcuts('Dashboard', [['F', 'Full screen (again, or Esc, to leave)'], ['Ctrl + Enter', 'Reload the data (in full screen)'],
    ['Ctrl + Z', 'Undo (while editing)'], ['Ctrl + Y', 'Redo (while editing)'], ['Delete', 'Delete the selected visual (while editing)'], ['Ctrl + D', 'Copy the selected visual (while editing)']]);

  // The ribbon (AnalyticsRibbon.jsx) sends window events { cmd: 'edit' | 'save' | 'cancel' | 'reload' | 'add', type }.
  useEffect(() => {
    const handle = (event) => { const { cmd, type } = event.detail || {}; commands.current[cmd]?.(type); };
    window.addEventListener('bi-command', handle);
    return () => window.removeEventListener('bi-command', handle);
  }, []);
  useEffect(() => {
    window.dispatchEvent(new CustomEvent('bi-dashboard-state', { detail: { open: Boolean(saved), editing: Boolean(draft), mayChange: Boolean(saved?.mayChange),
      selected: Boolean(draft?.tiles.some((t) => t.id === selected)), canUndo: history.canUndo, canRedo: history.canRedo } }));
  }, [saved, draft, selected, history.canUndo, history.canRedo]);
  useEffect(() => {
    const take = (event) => setRibbonSlot(event.detail || null);
    window.addEventListener('bi-format-slot', take);
    return () => window.removeEventListener('bi-format-slot', take);
  }, []);
  useEffect(() => {                                   // undo, redo, copy, delete (a text box keeps its own undo and Delete)
    if (!draft) return undefined;
    const key = (event) => {
      if (event.defaultPrevented || document.querySelector('[role=dialog], [aria-modal=true]')) return;
      const el = event.target instanceof Element ? event.target : null;
      if (el?.closest('input:not([type=checkbox], [type=radio], [type=color]), textarea, [contenteditable="true"], .cm-editor')) return;
      const letter = event.key.toLowerCase();
      const ctrl = (event.ctrlKey || event.metaKey) && !event.altKey;
      const run = (cmd) => { event.preventDefault(); commands.current[cmd]?.(); };
      if (ctrl && letter === 'z') run(event.shiftKey ? 'redo' : 'undo');
      else if (ctrl && letter === 'y') run('redo');
      else if (ctrl && letter === 'd' && selected) run('duplicate');
      else if (event.key === 'Delete' && !ctrl && !el?.closest('select')) {
        const own = el?.closest('.tile[data-tile]')?.dataset.tile || selected;
        if (own) { event.preventDefault(); commands.current.removeTile?.(own); }
      }
    };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [draft, selected]);
  useEffect(() => () => window.dispatchEvent(new CustomEvent('bi-dashboard-state', { detail: { open: false } })), []);
  const asking = useRef(0);
  const enterFull = useCallback(() => {
    const el = shell.current;
    if (!el) return;
    // fill the window at once; become the browser's full screen when (and if) the browser allows it. Some hosts
    // (an embedding page, an app's own browser) refuse or never answer: the window-filling view stays then.
    const ticket = ++asking.current;
    setFull('window');
    if (el.requestFullscreen && document.fullscreenEnabled !== false) {
      el.requestFullscreen({ navigationUI: 'hide' })
        .then(() => { if (ticket === asking.current) setFull('screen'); else document.exitFullscreen?.().catch(() => {}); })
        .catch(() => {});
    }
  }, []);
  const leaveFull = useCallback(() => {
    asking.current += 1;
    if (document.fullscreenElement) document.exitFullscreen?.().catch(() => {});
    setFull(false);
  }, []);
  useEffect(() => {                                   // Esc (or F11, or the browser's own button) ends the browser's full screen
    const changed = () => { if (!document.fullscreenElement) setFull((f) => (f === 'screen' ? false : f)); };
    document.addEventListener('fullscreenchange', changed);
    return () => document.removeEventListener('fullscreenchange', changed);
  }, []);
  useEffect(() => () => { if (document.fullscreenElement && document.fullscreenElement === shell.current) document.exitFullscreen?.().catch(() => {}); }, []);
  useEffect(() => {                                   // the screen's height, and the bar hides itself while the mouse rests
    if (!full) return undefined;
    let timer = 0;
    const size = () => setScreenH(window.innerHeight);
    const wake = () => { setIdle(false); clearTimeout(timer); timer = setTimeout(() => setIdle(true), 2600); };
    size(); wake();
    window.addEventListener('resize', size);
    window.addEventListener('pointermove', wake);
    window.addEventListener('keydown', wake);
    return () => { clearTimeout(timer); window.removeEventListener('resize', size); window.removeEventListener('pointermove', wake); window.removeEventListener('keydown', wake); };
  }, [full]);
  useEffect(() => {                                   // window-filling full screen: Esc leaves it
    if (full !== 'window') return undefined;
    const key = (event) => { if (event.key === 'Escape') { event.preventDefault(); setFull(false); } };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [full]);

  useEffect(() => {                                   // editing has started: add the visual the ribbon asked for
    if (pendingAdd && draft) { setPendingAdd(null); commands.current.add?.(pendingAdd); }
  }, [pendingAdd, draft]);

  useEffect(() => {
    setSaved(null); setDraft(null); setSelected(null); setResults({}); setPicks({}); setSlicers({}); setHover(null);
    setPaneItems(readPane(dashboardId)); cache.current.clear();
    source.dashboard(dashboardId).then((r) => setSaved(r.dashboard)).catch((e) => notify(e.message, 'error'));
  }, [dashboardId, notify, source]);

  const current = draft || saved;
  const tiles = useMemo(() => current?.tiles || [], [current]);

  // the dashboard's filters: saved ones, slicer choices and cross-filter clicks (each knows the tile it came from)
  const filters = useMemo(() => {
    const out = [...(current?.filters || [])];
    for (const tile of tiles) {
      const field = tile.groupBy?.[0];
      if (!field || !tile.dataset) continue;
      const base = { dataset: field.dataset || tile.dataset, column: field.column, ...(field.bucket ? { bucket: field.bucket } : {}), fromTile: tile.id };
      if (tile.type === 'slicer' && slicers[tile.id]?.length) out.push({ ...base, op: 'in', values: slicers[tile.id] });
      if (tile.type !== 'slicer' && tile.type !== 'ml' && tile.id in picks) out.push({ ...base, op: 'in', values: [picks[tile.id]] });
      else if (hover && hover.tile === tile.id && tile.type !== 'slicer' && tile.type !== 'ml') out.push({ ...base, op: 'in', values: [hover.value], hover: true });
    }
    out.push(...paneFilters(pane));
    // a drill-down link: the value filters every dataset of this dashboard that has that column
    const used = new Set(tiles.map((t) => t.dataset).filter(Boolean));
    for (const { column, value } of drilled) {
      for (const dataset of datasets.filter((d) => used.has(d.id))) {
        const found = dataset.columns.find((c) => c.name === column);
        if (found) out.push({ dataset: dataset.id, column, op: 'in', values: [found.kind === 'number' && value !== '' && !Number.isNaN(Number(value)) ? Number(value) : value] });
      }
    }
    return out;
  }, [current, tiles, slicers, picks, hover, pane, drilled, datasets]);

  // quiet: an automatic refresh; 'fresh': the Reload button. Both ask the data again; otherwise an answer read in the
  // last minute for the same visuals and filters is shown at once (the mouse moving over a chart and back).
  const load = useCallback(async (quiet) => {
    const ready = tiles.filter(tileReady);
    const ticket = ++asked.current;
    if (!ready.length) { setResults({}); return; }
    const queries = ready.map(tileQuery);
    const key = JSON.stringify([queries, filters.map(({ hover: _h, ...f }) => f)]);
    const kept = cache.current.get(key);
    if (!quiet && kept && Date.now() - kept.at < 60_000) { setResults(kept.results); return; }
    try {
      const { results: answers } = await source.queryBatch(queries, filters);
      if (ticket !== asked.current) return;          // a newer request is on its way
      const shown = Object.fromEntries(ready.map((tile, i) => [tile.id, answers[i]]));
      cache.current.set(key, { at: Date.now(), results: shown });
      if (cache.current.size > 40) cache.current.delete(cache.current.keys().next().value);
      setResults(shown);
      setLoadedAt(new Date());
    } catch (error) {
      if (ticket !== asked.current) return;
      if (quiet === true) return;                    // an automatic refresh that failed: keep what is shown, try again next time
      setResults(Object.fromEntries(ready.map((tile) => [tile.id, { error: error.message }])));
    }
  }, [tiles, filters, source]);

  useEffect(() => {
    const timer = setTimeout(() => load(), draft ? 350 : 0);   // while editing, wait until the changes settle
    return () => clearTimeout(timer);
  }, [load, draft]);

  useEffect(() => {                                   // refresh by itself (not while editing or in a hidden tab)
    if (!everySeconds || draft) return undefined;
    const timer = setInterval(() => { if (!document.hidden) load(true); }, everySeconds * 1000);
    return () => clearInterval(timer);
  }, [everySeconds, load, draft]);

  // F toggles full screen; Ctrl + Enter reloads while in it (not while typing or editing)
  useEffect(() => {
    const key = (event) => {
      if (event.defaultPrevented || typing(event.target) || draft || !saved) return;
      if (event.key.toLowerCase() === 'f' && !event.ctrlKey && !event.metaKey && !event.altKey) {
        if (document.querySelector('[role=dialog], [aria-modal=true]')) return;
        event.preventDefault();
        if (full) leaveFull(); else enterFull();
      } else if (full && event.key === 'Enter' && (event.ctrlKey || event.metaKey)) { event.preventDefault(); load('fresh'); }
    };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [full, draft, saved, enterFull, leaveFull, load]);

  useEffect(() => () => clearTimeout(hoverTimer.current), []);
  const usedDatasets = useMemo(() => new Set(tiles.map((t) => t.dataset).filter(Boolean)), [tiles]);
  if (!current) return <section className="card"><p className="muted">Loading the dashboard…</p></section>;

  const editing = Boolean(draft);
  const selectedTile = tiles.find((t) => t.id === selected);
  const setTile = (tile) => setDraft((d) => ({ ...d, tiles: d.tiles.map((t) => (t.id === tile.id ? tile : t)) }));
  const bottom = tiles.reduce((max, t) => Math.max(max, t.y + t.h), 0);
  const addTile = (type) => {
    const tile = blankTile(type, bottom, tiles.find((t) => t.dataset)?.dataset || datasets.find((d) => d.columns.length)?.id);
    setDraft((d) => ({ ...d, tiles: [...d.tiles, tile] }));
    setSelected(tile.id);
  };
  const pick = (tile) => (value) => setPicks((p) => {
    const next = { ...p };
    if (tile.id in next && sameValue(next[tile.id], value)) delete next[tile.id]; else next[tile.id] = value;
    return next;
  });

  const removeTile = (id) => {
    const gone = draft.tiles.find((t) => t.id === id);
    if (!gone) return;
    setDraft((d) => ({ ...d, tiles: d.tiles.filter((t) => t.id !== id) }));
    if (selected === id) setSelected(null);
    notify(`${gone.title ? `“${gone.title}”` : 'The visual'} was deleted. Ctrl+Z or Undo brings it back.`, 'ok');
  };
  const duplicateTile = (tile) => {
    const copy = { ...structuredClone(tile), id: newTileId(), x: 0, y: bottom, title: tile.title ? `${tile.title} (copy)`.slice(0, 120) : '' };
    setDraft((d) => ({ ...d, tiles: [...d.tiles, copy] }));
    setSelected(copy.id);
  };
  const cancelEdit = () => {
    if (!editing || busy) return;
    if (history.canUndo && !window.confirm('Leave without saving? The changes to this dashboard are lost.')) return;
    setDraft(null); setSelected(null);
  };

  const save = async () => {
    setBusy(true);
    try {
      const { dashboard } = await bi.saveDashboard(saved.id, { name: draft.name, description: draft.description, folder: draft.folder, tiles: draft.tiles, filters: draft.filters, theme: draft.theme || {} });
      setSaved(dashboard); setDraft(null); setSelected(null);
      notify('Dashboard saved.', 'ok'); onSaved?.();
    } catch (error) { notify(error.message, 'error'); } finally { setBusy(false); }
  };
  commands.current = {
    edit: () => { if (!editing && saved.mayChange) { leaveFull(); setDraft(structuredClone(saved)); } },
    fullscreen: () => { if (!editing) { if (full) leaveFull(); else enterFull(); } },
    save: () => { if (editing && draft.name.trim() && !busy) save(); },
    cancel: () => cancelEdit(),
    undo: () => { if (editing) history.undo(); },
    redo: () => { if (editing) history.redo(); },
    duplicate: () => { if (editing && selectedTile) duplicateTile(selectedTile); },
    removeTile: (id) => { if (editing) removeTile(id); },
    reload: () => load('fresh'),
    add: (type) => {
      if (editing) addTile(type);
      else if (saved.mayChange) { setDraft(structuredClone(saved)); setPendingAdd(type); }
    },
  };
  const remove = async () => {
    if (!window.confirm(`Delete the dashboard “${saved.name}”? This cannot be undone.`)) return;
    try { await bi.deleteDashboard(saved.id); notify('Dashboard deleted.', 'ok'); onDeleted?.(); } catch (error) { notify(error.message, 'error'); }
  };

  // drag a tile (by its head) or its corner: pointer moves are turned into grid cells
  const startDrag = (tile, mode) => (event) => {
    if (!editing || event.button !== 0) return;
    if (mode === 'move' && event.target.closest('button, input, select, details')) return;
    event.preventDefault();
    const box = grid.current.getBoundingClientRect();
    const col = (box.width + gap) / 12;
    const start = { x: event.clientX, y: event.clientY, tile };
    const move = (e) => {
      const dx = Math.round((e.clientX - start.x) / col);
      const dy = Math.round((e.clientY - start.y) / (ROW + gap));
      const t = start.tile;
      if (mode === 'move') setTile({ ...t, x: Math.max(0, Math.min(12 - t.w, t.x + dx)), y: Math.max(0, t.y + dy) });
      else setTile({ ...t, w: Math.max(1, Math.min(12 - t.x, t.w + dx)), h: Math.max(1, Math.min(40, t.h + dy)) });
    };
    const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
  };
  const nudge = (tile) => (event) => {                 // keyboard: arrows move, shift+arrows resize
    if (!editing || event.target !== event.currentTarget) return;
    const step = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key];
    if (!step) return;
    event.preventDefault();
    if (event.shiftKey) setTile({ ...tile, w: Math.max(1, Math.min(12 - tile.x, tile.w + step[0])), h: Math.max(1, tile.h + step[1]) });
    else setTile({ ...tile, x: Math.max(0, Math.min(12 - tile.w, tile.x + step[0])), y: Math.max(0, tile.y + step[1]) });
  };

  // the mouse over a category: after a short wait the other visuals show only that category; when it leaves, a
  // moment later, everything again (passing over several bars or moving to the next one does not flicker)
  const hoverOver = (tile) => (value) => {
    clearTimeout(hoverTimer.current);
    if (value === undefined) hoverTimer.current = setTimeout(() => setHover(null), 260);
    else hoverTimer.current = setTimeout(() => setHover((h) => (h && h.tile === tile.id && h.value === value ? h : { tile: tile.id, value })), 140);
  };
  const setPane = (items) => { setPaneItems(items); keepPane(dashboardId, items); };
  const paneCount = paneFilters(pane).length;

  const activeFilters = filters.filter((f) => f.fromTile && !f.hover);
  const tileName = (id) => tiles.find((t) => t.id === id)?.title || 'a visual';
  const showFull = Boolean(full) && !editing;
  // in full screen with "Fit", every row is as tall as the screen allows (never under 26 px: then it scrolls)
  const rowH = showFull && fit && bottom > 0
    ? Math.max(26, Math.floor((screenH - FULL_BAR - 28 - (drilled.length || activeFilters.length ? 40 : 0) - gap * (bottom - 1)) / bottom))
    : ROW;
  const refreshChoice = (
    <select className="dash-refresh" value={ownRefresh} aria-label="Refresh by itself" title={loadedAt ? `Refresh by itself · last ${loadedAt.toLocaleTimeString()}` : 'Refresh by itself'}
      onChange={(e) => { const s = Number(e.target.value); setOwnRefresh(s); try { if (s) localStorage.setItem(refreshKey, s); else localStorage.removeItem(refreshKey); } catch { /* private mode */ } }}>
      {[[0, 'Auto refresh: off'], [10, 'Every 10 s'], [30, 'Every 30 s'], [60, 'Every minute'], [300, 'Every 5 min'], [900, 'Every 15 min'], [3600, 'Every hour']].map(([s, text]) => <option key={s} value={s}>{text}</option>)}
    </select>
  );

  const themePane = draft ? <ThemeTab theme={draft.theme || {}} onChange={(next) => setDraft((d) => ({ ...d, theme: next }))} /> : null;
  return (
    <PaletteContext.Provider value={palette}>
    <TextContext.Provider value={words}>
    <div ref={shell} style={themeStyle((draft || saved)?.theme, dark)} className={`dash ${editing ? 'editing' : ''} ${selectedTile || (editing && themeOnly) ? 'with-pane' : ''}${!editing && paneOpen && tiles.length ? ' with-filters' : ''}${hover ? ' hovering' : ''}${showFull ? ` dash-full ${full === 'window' ? 'in-window' : ''}${idle ? ' idle' : ''}` : ''}`}
      aria-label={showFull ? `${saved.name}, full screen` : undefined}>
      {showFull && (
        <div className="dash-full-bar" role="toolbar" aria-label="Full screen">
          <b className="dash-full-name">{saved.name}</b>
          {loadedAt && <small className="dash-full-time" title="When the data was read">● {loadedAt.toLocaleTimeString()}</small>}
          <span className="grow" />
          {!embedded && refreshChoice}
          <button type="button" className={`btn sm ${fit ? 'on' : ''}`} aria-pressed={fit} onClick={() => setFit(!fit)} title="Make the whole dashboard fit the screen, or keep the sizes and scroll">{fit ? '⤢ Fit to screen' : '⇕ Scroll'}</button>
          <button type="button" className="btn sm" onClick={() => load('fresh')} title="Ask the data again (Ctrl + Enter)">↻ Reload</button>
          <button type="button" className="btn sm primary" onClick={leaveFull} title="Leave full screen (Esc or F)">✕ Exit</button>
        </div>
      )}
      <div className="dash-head" hidden={showFull}>
        <div className="dash-title">
          {editing ? (
            <input className="dash-name" value={draft.name} maxLength={120} aria-label="Dashboard name" onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
          ) : <h1>{saved.name}</h1>}
          {!editing && saved.description && <p className="muted">{saved.description}</p>}
          {!editing && <DataAge results={results} />}
          {editing && <input className="dash-desc" value={draft.description || ''} maxLength={500} placeholder="Description (optional)" aria-label="Description" onChange={(e) => setDraft({ ...draft, description: e.target.value })} />}
        </div>
        <div className="row">
          {!editing && actions}
          {!editing && embedded && loadedAt && <small className="muted">{loadedAt.toLocaleTimeString()}</small>}
          {!editing && !embedded && refreshChoice}
          {!editing && tiles.length > 0 && (
            <button type="button" className={`btn dash-hover-btn ${hoverOn ? 'on' : ''}`} aria-pressed={hoverOn}
              title={hoverOn ? 'Hover filter is on: the mouse over a bar, slice or row shows only that in the other visuals. Click to turn it off.' : 'Hover filter is off. Click to turn it on.'}
              onClick={() => { const next = !hoverOn; setHoverOn(next); setHover(null); try { localStorage.setItem('dash-hover-filter', next ? 'on' : 'off'); } catch { /* private mode */ } }}>
              ◎ Hover filter
            </button>
          )}
          {!editing && tiles.length > 0 && (
            <button type="button" className={`btn dash-pane-btn ${paneOpen ? 'on' : ''}`} aria-pressed={paneOpen} aria-controls="dash-filter-pane" onClick={() => setPaneOpen(!paneOpen)} title="Filters on every visual: lists with search, ranges, text">
              ⛃ Filters{paneCount > 0 && <span className="fp-count">{paneCount}</span>}
            </button>
          )}
          {!editing && <button type="button" className="btn" onClick={() => load('fresh')} title="Ask the data again">Reload</button>}
          {!editing && tiles.length > 0 && <button type="button" className="btn dash-full-btn" onClick={enterFull} title="Show only this dashboard on the whole screen (F)">⛶ Full screen</button>}
          {!editing && saved.mayChange && <button type="button" className="btn primary" onClick={() => setDraft(structuredClone(saved))}>Edit</button>}
          {!editing && saved.mayChange && <button type="button" className="btn danger" onClick={remove}>Delete</button>}
          {editing && <button type="button" className="btn" onClick={cancelEdit} disabled={busy}>Cancel</button>}
          {editing && <button type="button" className="btn primary" onClick={save} disabled={busy || !draft.name.trim()}>{busy ? 'Saving…' : 'Save dashboard'}</button>}
        </div>
      </div>

      {editing && (
        <div className="dash-add" role="toolbar" aria-label="Add a visual">
          <span className="dash-undo">
            <button type="button" className="btn small" onClick={history.undo} disabled={!history.canUndo} title="Undo (Ctrl+Z)">↶ Undo</button>
            <button type="button" className="btn small" onClick={history.redo} disabled={!history.canRedo} title="Redo (Ctrl+Y)">↷ Redo</button>
          </span>
          <span className="muted small">Add:</span>
          {VISUAL_TYPES.map(([id, name, path]) => (
            <button key={id} type="button" className="btn small" onClick={() => addTile(id)} title={`Add a ${name.toLowerCase()}`}><TypeIcon path={path} size={15} />{name}</button>
          ))}
          <span className="grow" />
          <button type="button" className={`btn small ${editTab === 'theme' && (themeOnly || selectedTile) ? 'on' : ''}`} onClick={() => { setEditTab('theme'); setThemeOnly(true); }}
            title="The theme of the whole dashboard: colours, text, visuals, page, filters">🎨 Theme</button>
        </div>
      )}

      {drilled.length > 0 && (
        <div className="dash-filters" role="status">
          <span className="muted small">Opened for:</span>
          {drilled.map((f) => (
            <span key={f.column} className="filter-chip">{f.column} = {f.value}
              <button type="button" aria-label="Show all, not only this value" onClick={() => setDrilled((d) => d.filter((x) => x.column !== f.column))}>×</button>
            </span>
          ))}
        </div>
      )}
      {activeFilters.length > 0 && (
        <div className="dash-filters" role="status">
          <span className="muted small">Filtered by:</span>
          {activeFilters.map((f) => (
            <span key={f.fromTile} className="filter-chip">
              {f.column}{f.bucket ? ` (${f.bucket})` : ''} = {f.values.map((v) => (v == null ? '(blank)' : String(v))).join(', ')}
              <small className="muted"> from {tileName(f.fromTile)}</small>
              <button type="button" aria-label="Remove this filter" onClick={() => {
                setPicks((p) => { const n = { ...p }; delete n[f.fromTile]; return n; });
                setSlicers((s) => { const n = { ...s }; delete n[f.fromTile]; return n; });
              }}>×</button>
            </span>
          ))}
          <button type="button" className="link-btn" onClick={() => { setPicks({}); setSlicers({}); }}>Clear all</button>
        </div>
      )}

      <div className="dash-body">
        {tiles.length === 0 ? (
          <div className="empty dash-empty">
            {editing ? 'Add a visual with the buttons above.' : saved.mayChange ? 'This dashboard is empty: press Edit and add visuals.' : 'This dashboard is empty.'}
          </div>
        ) : (
          <div className="dash-grid" ref={grid} style={{ gridAutoRows: `${rowH}px`, gap: `${gap}px` }}>
            {tiles.map((tile) => (
              <section key={tile.id} data-tile={tile.id} className={`tile ${selected === tile.id ? 'selected' : ''} ${tile.type}${tile.w >= 7 ? ' tile-wide' : ''}${tile.options?.style?.hideOnPhone ? ' phone-hide' : ''}${tile.options?.style?.locked ? ' locked' : ''}${tile.options?.style?.rotate ? ' turned' : ''}${tile.options?.style?.radius != null ? ' own-radius' : ''}`}
                style={{ gridColumn: `${tile.x + 1} / span ${tile.w}`, gridRow: `${tile.y + 1} / span ${tile.h}`, "--rows": tile.h, ...tileLook(tile.options?.style) }}
                tabIndex={editing ? 0 : undefined} onKeyDown={nudge(tile)}
                aria-label={tile.title || VISUAL_TYPES.find(([id]) => id === tile.type)?.[1]}>
                <header className="tile-head" onPointerDown={tile.options?.style?.locked ? undefined : startDrag(tile, 'move')}>
                  <h3 style={titleLook(tile.options?.style)}>{tile.title || (editing ? <span className="muted">{VISUAL_TYPES.find(([id]) => id === tile.type)?.[1]} (no title)</span> : '')}</h3>
                  <TileInfo result={results[tile.id]} />
                  {editing && <button type="button" className="btn small" onClick={() => { setSelected(tile.id === selected ? null : tile.id); setEditTab('build'); }}>{selected === tile.id ? 'Close' : 'Fields'}</button>}
                </header>
                <div className="tile-body">
                  {tileReady(tile) ? (
                    <Visual tile={tile} result={results[tile.id]}
                      picked={tile.id in picks ? picks[tile.id] : hover?.tile === tile.id ? hover.value : undefined}
                      onPick={editing ? undefined : pick(tile)} onHover={editing || !hoverOn ? undefined : hoverOver(tile)} slicerValues={slicers[tile.id]}
                      onSlicer={(values) => setSlicers((s) => ({ ...s, [tile.id]: values }))} />
                  ) : (
                    <div className="viz-empty">{editing ? <button type="button" className="link-btn" onClick={() => { setSelected(tile.id); setEditTab('build'); }}>Choose the fields of this visual</button> : 'Not set up yet'}</div>
                  )}
                  {editing && results[tile.id]?.ambiguous && (
                    <PathChooser ambiguous={results[tile.id].ambiguous}
                      onChoose={(dataset, chain) => setTile({ ...tile, paths: { ...(tile.paths || {}), [dataset]: chain } })} />
                  )}
                  {!editing && results[tile.id]?.ambiguous && <small className="muted">The owner of this dashboard has to choose how this visual joins its data.</small>}
                </div>
                {editing && !tile.options?.style?.locked && <span className="tile-resize" onPointerDown={startDrag(tile, 'resize')} aria-hidden="true" title="Drag to resize" />}
                {editing && tile.options?.style?.locked && <span className="tile-lock" title="Locked: unlock it in Look" aria-label="Locked">🔒</span>}
              </section>
            ))}
          </div>
        )}
        {!editing && paneOpen && tiles.length > 0 && (
          <div id="dash-filter-pane" className="dash-pane-wrap">
            <FilterPane items={pane} onChange={setPane} datasets={datasets} usedDatasets={usedDatasets} source={source}
              otherFilters={filters.filter((f) => !f.hover && f.fromTile)} onClose={() => setPaneOpen(false)} />
          </div>
        )}
        {editing && selectedTile && (
          <VisualEditor tile={selectedTile} datasets={datasets} relationships={relationships} onChange={setTile}
            onRemove={() => removeTile(selectedTile.id)} onDuplicate={() => duplicateTile(selectedTile)}
            onUndo={history.canUndo ? history.undo : undefined} onRedo={history.canRedo ? history.redo : undefined}
            onClose={() => { setSelected(null); setThemeOnly(false); }} tab={editTab} onTab={setEditTab} themePane={themePane} />
        )}
        {editing && !selectedTile && themeOnly && (
          <aside className="viz-editor" aria-label="Dashboard theme">
            <div className="viz-editor-head"><strong>Dashboard</strong><span className="spacer" />
              <button type="button" className="btn small" onClick={() => setThemeOnly(false)} aria-label="Close the theme settings">Done</button></div>
            <EditTabs tab="theme" onTab={() => {}} only={['theme']} />
            <p className="muted small">Click Fields on a visual for its Build and Format tabs.</p>
            {themePane}
          </aside>
        )}
      </div>
    </div>
    {editing && selectedTile && ribbonSlot && createPortal(
      <FormatPane place="ribbon" tile={selectedTile} onChange={setTile} onRemove={() => removeTile(selectedTile.id)} onDuplicate={() => duplicateTile(selectedTile)}
        onUndo={history.canUndo ? history.undo : undefined} onRedo={history.canRedo ? history.redo : undefined} />, ribbonSlot)}
    </TextContext.Provider>
    </PaletteContext.Provider>
  );
}

const SHADOW = ['none', '0 1px 3px rgb(var(--sh) / .12)', '0 6px 16px rgb(var(--sh) / .16)', '0 14px 34px rgb(var(--sh) / .24)', '6px 6px 0 rgb(var(--sh) / .85)'];
/** The title of a visual: its own font, size, colour… (Format → Title). */
function titleLook(style) {
  if (!style) return undefined;
  const out = {};
  if (style.titleFont) out.fontFamily = fontCss(style.titleFont);
  if (style.titleSize) out.fontSize = `${Math.max(8, Math.min(72, Number(style.titleSize) || 13))}px`;
  if (style.titleBold === false) out.fontWeight = 400;
  if (style.titleItalic) out.fontStyle = 'italic';
  if (/^#[0-9a-f]{6}$/i.test(style.titleColor || '')) out.color = style.titleColor;
  if (['center', 'right'].includes(style.titleAlign)) out.textAlign = style.titleAlign;
  return out;
}

/** A tile's own look (options.style, VisualEditor → Look) as inline CSS; nothing set = the theme's look. */
function tileLook(style) {
  if (!style) return {};
  const out = {};
  if (style.shadow != null) {
    const hex = /^#[0-9a-f]{6}$/i.test(style.shadowColor || '') ? style.shadowColor : '#0f172a';
    out['--sh'] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)).join(' ');
    out.boxShadow = SHADOW[Math.max(0, Math.min(4, Number(style.shadow) || 0))];
  }
  // corners and turn go through variables (analytics.css): the theme's corner rule is !important, and the tiles'
  // rise-in animation holds `transform` (the separate `rotate` property is free)
  if (style.radius != null) out['--tile-radius'] = `${Math.max(0, Math.min(28, Number(style.radius)))}px`;
  if (style.rotate) out['--tile-rotate'] = `${Math.max(-180, Math.min(180, Number(style.rotate)))}deg`;
  if (style.background === 'none') out.background = 'transparent';
  else if (/^#[0-9a-f]{6}$/i.test(style.background || '')) out.background = style.background;
  if (style.border === false) out.borderColor = 'transparent';
  return out;
}
