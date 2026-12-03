// The parts only maps and heatmaps need (geography, colour scales, rippling points), loaded on top of echartsSetup.js.
import * as echarts from 'echarts/core';
import { EffectScatterChart, HeatmapChart, MapChart } from 'echarts/charts';
import { GeoComponent, VisualMapComponent } from 'echarts/components';

echarts.use([EffectScatterChart, HeatmapChart, MapChart, GeoComponent, VisualMapComponent]);
