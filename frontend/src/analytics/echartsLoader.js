// Loads the chart library the first time a chart is drawn (it is the biggest part of the frontend): the usual charts
// first, the map and heatmap parts only when such a chart is on the page.
let base = null;
let maps = null;

export function loadEcharts({ withMaps = false } = {}) {
  if (!base) base = import('./echartsSetup.js').then((module) => module.default).catch((error) => { base = null; throw error; });
  if (!withMaps) return base;
  if (!maps) maps = base.then((echarts) => import('./echartsMaps.js').then(() => echarts)).catch((error) => { maps = null; throw error; });
  return maps;
}

/** Does this chart option need the map / heatmap parts? */
export function needsMaps(option) {
  return Boolean(option?.geo || option?.visualMap || (option?.series || []).some((item) => ['map', 'heatmap', 'effectScatter'].includes(item.type)));
}
