// The chart library with only the parts the usual visuals use (bars, lines, pies, scatter). Loaded on demand
// (echartsLoader.js), so the Analytics page, the Report Server and the Designer start without it.
import * as echarts from 'echarts/core';
import { BarChart, LineChart, PieChart, ScatterChart } from 'echarts/charts';
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';
import { LegacyGridContainLabel, UniversalTransition } from 'echarts/features';   // echarts 6: grid.containLabel; morphing between results

echarts.use([BarChart, LineChart, PieChart, ScatterChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer,
  LegacyGridContainLabel, UniversalTransition]);

export default echarts;
