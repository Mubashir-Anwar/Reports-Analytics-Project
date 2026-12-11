// One visual: a chart (ECharts), a KPI card, a table or a slicer, drawn from a query result {columns, rows}.
// Colours: the validated categorical palette (separate light and dark steps), assigned in fixed order by entity.
// Text uses the theme's text colours, never a series colour; one value axis only; a legend from 2 series on.
import { useContext, useEffect, useMemo, useRef, useState } from 'react';
import { PaletteContext, TextContext } from './DashTheme.jsx';
import { useFonts } from '../fontStore.js';
import { columnIndex, linkHref } from './links.js';
import { loadEcharts, needsMaps } from './echartsLoader.js';
import { useLook } from '../shared/ThemeMenu.jsx';
import { formatNumber } from './api.js';
import MlResult, { mlOption } from './MlResult.jsx';
import { countryOf, loadWorld, placeOf } from './worldMap.js';

const NONE = Symbol('none');

const SERIES = {
  light: ['#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#e87ba4', '#008300', '#6250d6', '#e34948'],
  dark: ['#3987e5', '#d95926', '#199e70', '#c98500', '#d55181', '#0ca30c', '#9085e9', '#e66767'],
};
const MAX_SLICES = 8;          // more categories fold into "Other" (never a generated 9th colour)
const BLANK = '(blank)';

const cssVar = (name, fallback) => getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
const label = (value) => (value === null || value === undefined || value === '' ? BLANK : String(value));

function themeColors(dark) {
  return {
    series: dark ? SERIES.dark : SERIES.light,
    text: cssVar('--text', dark ? '#e5e7eb' : '#0f172a'),
    muted: cssVar('--muted', dark ? '#94a3b8' : '#64748b'),
    line: cssVar('--line', dark ? '#334155' : '#e2e8f0'),
    panel: cssVar('--panel', dark ? '#0f172a' : '#ffffff'),
  };
}

/** Rows → categories and series. With a second group field (legend) the values are pivoted into one series per legend value. */
function shape(result) {
  const groups = result.columns.filter((c) => c.role === 'group');
  const values = result.columns.filter((c) => c.role === 'value');
  const g = groups.length;
  if (g >= 2) {
    const categories = []; const raw = []; const names = []; const cells = new Map();
    for (const row of result.rows) {
      const cat = label(row[0]); const name = label(row[1]);
      if (!categories.includes(cat)) { categories.push(cat); raw.push(row[0]); }
      if (!names.includes(name)) names.push(name);
      cells.set(`${cat}\u0000${name}`, row[g]);
    }
    return { categories, raw, series: names.map((name) => ({ name, data: categories.map((cat) => cells.get(`${cat}\u0000${name}`) ?? null) })), valueColumn: values[0] };
  }
  return {
    categories: result.rows.map((row) => label(row[0])),
    raw: result.rows.map((row) => row[0]),
    series: values.map((column, index) => ({ name: column.label, data: result.rows.map((row) => row[g + index]) })),
    valueColumn: values[0],
  };
}

/** Map: countries coloured by value, and bubbles (latitude / longitude columns, or well-known places by name). */
export function mapData(tile, result) {
  const g = result.columns.filter((c) => c.role === 'group').length;
  const countries = new Map(); const points = []; const unknown = [];
  for (const row of result.rows) {
    const value = row[g];
    if (tile.options?.mapBy === 'points') {
      const lat = Number(row[0]); const lon = Number(row[1]);
      if (row[0] === null || row[1] === null || !(Math.abs(lat) <= 90) || !(Math.abs(lon) <= 180)) { unknown.push(`${label(row[0])}, ${label(row[1])}`); continue; }
      points.push({ name: g > 2 ? label(row[2]) : `${lat}, ${lon}`, value: [lon, lat, value] });
      continue;
    }
    const country = countryOf(row[0]);
    const place = country ? null : placeOf(row[0]);
    if (country) {
      const found = countries.get(country);
      countries.set(country, found ? { ...found, value: (found.value || 0) + (value || 0) } : { name: country, value, raw: row[0] });
    } else if (place) points.push({ name: label(row[0]), raw: row[0], value: [...place, value] });
    else unknown.push(label(row[0]));
  }
  return { countries: [...countries.values()], points, unknown };
}

function mapOption(tile, result, colors, dark) {
  const { countries, points } = mapData(tile, result);
  const fmt = (v) => formatNumber(v, tile.options?.format);
  const name = result.columns.find((c) => c.role === 'value')?.label || '';
  const spread = (list) => { const n = list.filter((v) => typeof v === 'number'); return [Math.min(0, ...n), Math.max(...n, 1e-9)]; };
  const [low, high] = spread(countries.map((c) => c.value));
  const [, most] = spread(points.map((p) => Math.abs(p.value[2] || 0)));
  // points only: zoom to where they are
  let zoom = {};
  if (points.length && !countries.length) {
    const lons = points.map((p) => p.value[0]); const lats = points.map((p) => p.value[1]);
    const pad = Math.max(3, (Math.max(...lons) - Math.min(...lons)) * 0.2, (Math.max(...lats) - Math.min(...lats)) * 0.2);
    zoom = { boundingCoords: [[Math.max(-180, Math.min(...lons) - pad), Math.min(85, Math.max(...lats) + pad)], [Math.min(180, Math.max(...lons) + pad), Math.max(-60, Math.min(...lats) - pad)]] };
  }
  const land = dark ? '#2b3347' : '#e6eaf2';
  const tip = { backgroundColor: colors.panel, borderColor: colors.line, textStyle: { color: colors.text, fontSize: 12 } };
  return {
    tooltip: { ...tip, trigger: 'item', formatter: (p) => { const v = Array.isArray(p.value) ? p.value[2] : p.value; return Number.isFinite(v) ? `${p.name}<br>${name}: <b>${fmt(v)}</b>` : p.name; } },
    visualMap: countries.length ? { type: 'continuous', min: low, max: high, seriesIndex: 0, left: 6, bottom: 6, itemHeight: 70, itemWidth: 10, calculable: false, text: [fmt(high), fmt(low)],
      textStyle: { color: colors.muted, fontSize: 11 }, inRange: { color: dark ? ['#1c3a63', '#6db1ff'] : ['#cfe2fa', '#1551a3'] } } : undefined,
    geo: { map: 'world', roam: true, scaleLimit: { min: 0.8, max: 40 }, top: 4, bottom: 4, left: 4, right: 4, ...(zoom.boundingCoords ? zoom : { boundingCoords: [[-170, 80], [190, -56]] }),
      itemStyle: { areaColor: land, borderColor: colors.panel, borderWidth: 0.6 }, emphasis: { itemStyle: { areaColor: undefined }, label: { show: false } }, select: { disabled: true }, label: { show: false } },
    series: [
      { type: 'map', geoIndex: 0, data: countries },
      { type: 'scatter', coordinateSystem: 'geo', data: points, symbolSize: (v) => 7 + 25 * Math.sqrt(Math.abs(v[2] || 0) / most),
        itemStyle: { color: colors.series[1], opacity: 0.75, borderColor: colors.panel, borderWidth: 1 },
        label: { show: points.length <= 15 && tile.options?.labels !== false, formatter: '{b}', position: 'right', color: colors.text, fontSize: 11 }, emphasis: { itemStyle: { opacity: 1 } } },
    ],
  };
}

function chartOption(tile, result, colors, dark) {
  if (tile.type === 'ml') return mlOption(result.ml, colors);
  if (tile.type === 'map') return mapOption(tile, result, colors, dark);
  const format = tile.options?.format || '';
  const fmt = (v) => formatNumber(v, format);
  const axisText = { color: colors.muted, fontSize: 11 };
  const tooltip = { trigger: 'axis', backgroundColor: colors.panel, borderColor: colors.line, textStyle: { color: colors.text, fontSize: 12 },
    valueFormatter: fmt, axisPointer: { type: tile.type === 'line' || tile.type === 'area' ? 'line' : 'shadow', lineStyle: { color: colors.muted } } };
  const legend = { show: false, top: 0, type: 'scroll', textStyle: { color: colors.text, fontSize: 11 }, icon: 'roundRect', itemWidth: 10, itemHeight: 10 };

  if (tile.type === 'pie' || tile.type === 'donut') {
    const g = result.columns.filter((c) => c.role === 'group').length;
    let items = result.rows.map((row) => ({ name: label(row[0]), raw: row[0], value: row[g] }));
    items.sort((a, b) => (b.value ?? 0) - (a.value ?? 0));
    if (items.length > MAX_SLICES) {
      const rest = items.slice(MAX_SLICES - 1);
      items = [...items.slice(0, MAX_SLICES - 1), { name: 'Other', raw: undefined, value: rest.reduce((s, i) => s + (i.value || 0), 0), other: true }];
    }
    return {
      color: colors.series,
      tooltip: { trigger: 'item', backgroundColor: colors.panel, borderColor: colors.line, textStyle: { color: colors.text, fontSize: 12 },
        formatter: (p) => `${p.marker}${p.name}: <b>${fmt(p.value)}</b> (${p.percent}%)` },
      legend: { ...legend, show: true, bottom: 0, top: 'auto' },
      series: [{ type: 'pie', radius: tile.type === 'donut' ? ['46%', '70%'] : [0, '70%'], center: ['50%', '45%'],
        itemStyle: { borderColor: colors.panel, borderWidth: 2, borderRadius: 4 },
        label: { color: colors.text, fontSize: 11, formatter: '{b}' }, labelLine: { lineStyle: { color: colors.muted } },
        data: items }],
    };
  }

  if (tile.type === 'scatter') {
    const g = result.columns.filter((c) => c.role === 'group').length;
    const values = result.columns.filter((c) => c.role === 'value');
    return {
      color: colors.series,
      grid: { left: 8, right: 16, top: 16, bottom: 8, containLabel: true },
      tooltip: { trigger: 'item', backgroundColor: colors.panel, borderColor: colors.line, textStyle: { color: colors.text, fontSize: 12 },
        formatter: (p) => `<b>${label(p.data[2])}</b><br>${values[0]?.label}: ${fmt(p.data[0])}<br>${values[1]?.label}: ${fmt(p.data[1])}` },
      xAxis: { type: 'value', name: values[0]?.label, nameLocation: 'middle', nameGap: 26, nameTextStyle: axisText, axisLabel: { ...axisText, formatter: fmt },
        splitLine: { lineStyle: { color: colors.line, opacity: 0.6 } } },
      yAxis: { type: 'value', name: values[1]?.label, nameTextStyle: axisText, axisLabel: { ...axisText, formatter: fmt }, splitLine: { lineStyle: { color: colors.line, opacity: 0.6 } } },
      series: [{ type: 'scatter', symbolSize: 10, itemStyle: { borderColor: colors.panel, borderWidth: 2 },
        data: result.rows.map((row) => [row[g], row[g + 1], row[0]]) }],
    };
  }

  const { categories, series } = shape(result);
  const horizontal = tile.type === 'bar';
  const stacked = Boolean(tile.options?.stacked) && series.length > 1;
  const kind = tile.type === 'line' || tile.type === 'area' ? 'line' : 'bar';
  const categoryAxis = { type: 'category', data: categories, axisLabel: { ...axisText, hideOverlap: true }, axisLine: { lineStyle: { color: colors.line } }, axisTick: { show: false } };
  // the last label of a horizontal value axis ends at the edge, so it is never cut off
  const valueAxis = { type: 'value', axisLabel: { ...axisText, formatter: fmt, alignMaxLabel: horizontal ? 'right' : undefined }, splitLine: { lineStyle: { color: colors.line, opacity: 0.6 } } };
  return {
    color: colors.series,
    grid: { left: 8, right: 16, top: series.length > 1 ? 30 : 12, bottom: 8, containLabel: true },
    tooltip,
    legend: { ...legend, show: series.length > 1 },
    xAxis: horizontal ? valueAxis : categoryAxis,
    yAxis: horizontal ? { ...categoryAxis, inverse: true } : valueAxis,
    series: series.map((item) => ({
      name: item.name, type: kind, data: item.data, stack: stacked ? 'all' : undefined,
      barMaxWidth: 36, barGap: '12%',
      itemStyle: kind === 'bar' ? { borderRadius: stacked ? 0 : (horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0]), borderColor: colors.panel, borderWidth: stacked ? 1 : 0 } : undefined,
      lineStyle: kind === 'line' ? { width: 2 } : undefined,
      symbol: 'circle', symbolSize: 8, showSymbol: categories.length <= 24,
      areaStyle: tile.type === 'area' ? { opacity: stacked ? 0.55 : 0.18 } : undefined,
      smooth: false,
      label: tile.options?.labels ? { show: true, position: horizontal ? 'right' : 'top', color: colors.text, fontSize: 10, formatter: (p) => fmt(p.value) } : undefined,
    })),
  };
}

const calm = () => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

/** Motion for every chart: bars grow one after another, lines draw from the left, donuts sweep open, and a new
 *  result morphs from the old one. Off when the computer asks for less motion. */
function animated(option, type) {
  if (calm()) return { ...option, animation: false };
  const stagger = (index) => Math.min(index * 45, 700);
  const series = (option.series || []).map((item, s) => ({
    ...item,
    universalTransition: true,
    animationDelay: item.type === 'bar' ? (index) => stagger(index) + s * 120 : item.type === 'scatter' ? (index) => Math.min(index * 12, 500) : 0,
    ...(item.type === 'pie' ? { animationType: 'expansion', animationTypeUpdate: 'transition', animationEasing: 'cubicOut' } : {}),
    ...(item.type === 'line' ? { animationEasing: 'cubicInOut', animationDuration: 1100 } : {}),
    emphasis: { focus: type === 'pie' || type === 'donut' ? 'self' : 'series', scale: true, ...(item.emphasis || {}),
      itemStyle: { shadowBlur: 0, shadowOffsetX: 3, shadowOffsetY: 3, shadowColor: 'rgba(0,0,0,.28)', ...(item.emphasis?.itemStyle || {}) } },
  }));
  return { ...option, animation: true, animationDuration: 900, animationEasing: 'cubicOut', animationDurationUpdate: 650,
    animationEasingUpdate: 'cubicInOut', animationThreshold: 4000, series };
}

/** The chart's small texts in the size of the theme (they are 10 to 12 px otherwise). */
function sized(option, size) {
  if (!size) return option;
  const walk = (value) => {
    if (!value || typeof value !== 'object') return value;
    if (Array.isArray(value)) return value.map(walk);
    return Object.fromEntries(Object.entries(value).map(([key, v]) => [key, key === 'fontSize' && typeof v === 'number' ? size : key === 'data' ? v : walk(v)]));
  };
  return walk(option);
}

function Chart({ tile, result, selected, onPick, onHover }) {
  const box = useRef(null);
  const chart = useRef(null);
  const [look] = useLook();
  const dark = look.mode === 'dark' || (look.mode === 'system' && window.ReportingLook.isDark());
  const palette = useContext(PaletteContext);       // the dashboard's own series colours (Theme tab), if it has them
  const words = useContext(TextContext);           // and its text: font, colour, size
  const fonts = useFonts(false);                   // an own font that has just loaded: draw again
  const option = useMemo(() => {
    const colors = { ...themeColors(dark), ...(palette ? { series: palette } : {}), ...(words?.color ? { text: words.color, muted: words.color } : {}) };
    const drawing = animated(chartOption(tile, result, colors, dark), tile.type);
    return words ? { ...sized(drawing, words.size), ...(words.font ? { textStyle: { fontFamily: words.font } } : {}) } : drawing;
  }, [tile, result, dark, look, palette, words, fonts]); // eslint-disable-line react-hooks/exhaustive-deps

  const drawn = useRef(false);
  const [ready, setReady] = useState(false);     // the chart library arrives on the first chart (echartsLoader.js)
  // once a map or heatmap was shown: the chart is made again after their parts arrive, because a chart made earlier
  // never uses them (a heatmap in it would be all one colour)
  const mapped = useRef(false);
  if (needsMaps(option)) mapped.current = true;
  const withMaps = mapped.current;
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let gone = false;
    let observer = null;
    loadEcharts({ withMaps }).then((echarts) => {
      if (gone || !box.current) return;
      chart.current = echarts.init(box.current, null, { renderer: 'canvas' });
      observer = new ResizeObserver(() => chart.current?.resize());
      observer.observe(box.current);
      setReady(true);
    }).catch(() => { if (!gone) setFailed(true); });
    return () => { gone = true; observer?.disconnect(); chart.current?.dispose(); chart.current = null; drawn.current = false; setReady(false); };
  }, [withMaps]);
  // the first time a full draw (with the grow-in); after that the old chart morphs into the new one
  // (a map and a model's result always start afresh: a forecast's legend and colours must not stay behind in the
  // correlation after it, nor the groups that are gone)
  const afresh = tile.type === 'map' || tile.type === 'ml';
  useEffect(() => {
    if (!chart.current) return undefined;
    chart.current.setOption(option, { notMerge: !drawn.current || afresh, lazyUpdate: false });
    drawn.current = true;
    return undefined;
  }, [option, ready]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const instance = chart.current;
    if (!instance) return undefined;
    // the category under the mouse: a value, or NONE (nothing that filters: scatter, "Other", an axis…)
    const valueOf = (params) => {
      if (tile.type === 'scatter' || tile.type === 'ml') return NONE;
      if (tile.type === 'map') return params.data && 'raw' in params.data ? params.data.raw : NONE;
      if (tile.type === 'pie' || tile.type === 'donut') return params.data?.other ? NONE : (params.data?.raw ?? null);
      if (params.dataIndex === undefined) return NONE;
      return shape(result).raw[params.dataIndex] ?? null;
    };
    const click = (params) => { const value = valueOf(params); if (onPick && value !== NONE) onPick(value); };
    // hover: the dashboard follows the mouse (Dashboard.jsx waits a moment, so passing over bars does not flicker)
    const over = (params) => { const value = valueOf(params); if (onHover && value !== NONE) onHover(value); };
    const out = () => onHover?.(undefined);
    instance.on('click', click);
    instance.on('mouseover', over);
    instance.on('mouseout', out);
    instance.on('globalout', out);
    return () => { instance.off('click', click); instance.off('mouseover', over); instance.off('mouseout', out); instance.off('globalout', out); };
  }, [onPick, onHover, result, tile.type, ready]);
  // the picked category stays strong, the others fade (cross-filter highlight)
  useEffect(() => {
    const instance = chart.current;
    if (!instance) return;
    instance.dispatchAction({ type: 'downplay' });
    if (selected !== undefined && tile.type !== 'ml' && tile.type !== 'map') {
      const { raw } = shape(result);
      const index = tile.type === 'pie' || tile.type === 'donut'
        ? (option.series[0].data || []).findIndex((item) => item.raw === selected)
        : raw.findIndex((value) => value === selected);
      if (index >= 0) instance.dispatchAction({ type: 'highlight', dataIndex: index });
    }
  }, [selected, result, option, tile.type, ready]);
  if (failed) return <div className="viz-empty">The charts could not be loaded. Reload the page.</div>;
  return <div ref={box} className="viz-chart" role="img" aria-label={tile.title || 'Chart'} aria-busy={!ready} />;
}

function MapVisual(props) {
  const [state, setState] = useState('loading');
  useEffect(() => { loadWorld().then(() => setState('ready')).catch(() => setState('failed')); }, []);
  if (state !== 'ready') return <div className="viz-empty">{state === 'failed' ? 'The map could not be loaded. Reload the page.' : 'Loading the map…'}</div>;
  const { unknown, countries, points } = mapData(props.tile, props.result);
  return (
    <div className="viz-map">
      <Chart {...props} />
      {unknown.length > 0 && <small className="muted" title={unknown.slice(0, 40).join(', ')}>{countries.length + points.length === 0 ? 'None of these places is known. Use country names, or latitude and longitude columns. ' : ''}Not on the map: {unknown.slice(0, 3).join(', ')}{unknown.length > 3 ? ` and ${unknown.length - 3} more` : ''}</small>}
    </div>
  );
}

/** A number that counts up to its value (from the value before, after a filter). */
function useCountUp(target) {
  const [shown, setShown] = useState(typeof target === 'number' && !calm() ? 0 : target);
  const from = useRef(typeof target === 'number' ? 0 : target);
  useEffect(() => {
    if (typeof target !== 'number' || !Number.isFinite(target) || calm()) { setShown(target); from.current = target; return undefined; }
    const start = typeof from.current === 'number' ? from.current : 0;
    const began = performance.now();
    let frame;
    const step = (now) => {
      const t = Math.min(1, (now - began) / 900);
      const eased = 1 - (1 - t) ** 3;
      const value = start + (target - start) * eased;
      setShown(t < 1 ? (Number.isInteger(target) ? Math.round(value) : value) : target);
      if (t < 1) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    from.current = target;
    return () => cancelAnimationFrame(frame);
  }, [target]);
  return shown;
}

function Kpi({ tile, result }) {
  const value = result.rows[0]?.[0];
  const second = result.columns[1] ? result.rows[0]?.[1] : undefined;
  const counting = useCountUp(value);
  return (
    <div className="viz-kpi">
      <strong>{formatNumber(counting, tile.options?.format)}</strong>
      <span>{result.columns[0]?.label}</span>
      {second !== undefined && <small>{result.columns[1].label}: {formatNumber(second, tile.options?.format)}</small>}
    </div>
  );
}

function Table({ tile, result, selected, onPick, onHover }) {
  const groupIndex = result.columns.findIndex((c) => c.role === 'group');
  // Links (tile.options.links): the cells of a column open a web page, an e-mail, a report or another dashboard
  const links = {};
  for (const link of tile.options?.links || []) { const at = columnIndex(result.columns, link.column); if (at >= 0 && !(at in links)) links[at] = link; }
  const cell = (value, i, row) => {
    const text = result.columns[i]?.kind === 'number' ? formatNumber(value, tile.options?.format) : label(value);
    const target = links[i] && linkHref(links[i], row, result.columns);
    if (!target) return text;
    return <a className="viz-link" href={target.href} title={links[i].tooltip || undefined} onClick={(e) => e.stopPropagation()}
      {...(target.newTab ? { target: '_blank', rel: 'noopener noreferrer' } : {})}>{text}</a>;
  };
  return (
    <div className="viz-table-wrap">
      <table className="viz-table">
        <thead><tr>{result.columns.map((c, i) => <th key={i} className={c.kind === 'number' ? 'num' : ''}>{c.label}</th>)}</tr></thead>
        <tbody>
          {result.rows.map((row, r) => (
            <tr key={r} className={groupIndex >= 0 && selected !== undefined && row[groupIndex] === selected ? 'picked' : ''}
              onClick={groupIndex >= 0 && onPick ? () => onPick(row[groupIndex]) : undefined}
              onMouseEnter={groupIndex >= 0 && onHover ? () => onHover(row[groupIndex]) : undefined}
              onMouseLeave={groupIndex >= 0 && onHover ? () => onHover(undefined) : undefined}>
              {row.map((value, i) => <td key={i} className={result.columns[i]?.kind === 'number' ? 'num' : ''}>{cell(value, i, row)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
      {result.truncated && <p className="muted small">Showing the first {result.rowCount.toLocaleString()} rows.</p>}
    </div>
  );
}

function Slicer({ result, chosen, onChange }) {
  const [search, setSearch] = useState('');
  const values = result.rows.map((row) => row[0]);
  const shown = values.filter((value) => label(value).toLowerCase().includes(search.toLowerCase()));
  const set = new Set(chosen || []);
  const toggle = (value) => { const next = new Set(set); if (next.has(value)) next.delete(value); else next.add(value); onChange([...next]); };
  return (
    <div className="viz-slicer">
      {values.length > 8 && <input type="search" placeholder="Search…" value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Search values" />}
      <div className="viz-slicer-list">
        {shown.map((value, i) => (
          <label key={i} className="check"><input type="checkbox" checked={set.has(value)} onChange={() => toggle(value)} /> {label(value)}
            <small className="muted">{result.rows[values.indexOf(value)]?.[1]?.toLocaleString()}</small></label>
        ))}
      </div>
      {set.size > 0 && <button type="button" className="link-btn" onClick={() => onChange([])}>Clear ({set.size})</button>}
    </div>
  );
}

/** The body of a tile. `picked` = the value this tile filtered the dashboard by (cross-filter), `onPick(value)` to change it. */
export default function Visual({ tile, result, picked, onPick, onHover, slicerValues, onSlicer, full }) {
  if (!result) return <div className="viz-empty">Loading…</div>;
  if (result.error) return <div className="viz-empty error" role="alert">{result.error}</div>;
  if (tile.type === 'ml') return result.ml ? <MlResult ml={result.ml} full={full} truncated={result.truncated} chart={<Chart tile={tile} result={result} />} /> : <div className="viz-empty">Choose an analysis</div>;
  if (!result.rows.length && tile.type !== 'slicer') return <div className="viz-empty">No data for these filters</div>;
  if (tile.type === 'kpi') return <Kpi tile={tile} result={result} />;
  if (tile.type === 'table') return <Table tile={tile} result={result} selected={picked} onPick={onPick} onHover={onHover} />;
  if (tile.type === 'slicer') return <Slicer result={result} chosen={slicerValues} onChange={onSlicer} />;
  if (tile.type === 'map') return <MapVisual tile={tile} result={result} selected={picked} onPick={tile.options?.mapBy === 'points' ? undefined : onPick} onHover={tile.options?.mapBy === 'points' ? undefined : onHover} />;
  return <Chart tile={tile} result={result} selected={picked} onPick={onPick} onHover={onHover} />;
}
