import { useEffect, useRef } from 'react';
import './motion3d.css';

/** PixelFX in 3D: a small city of pixel bars (a 3D bar chart), drawn on a canvas with our own projection — no library.
 *  - the bars grow out of the floor, then move to new values every few seconds;
 *  - the camera swings slowly round the chart; the pointer turns it (and the keyboard focus does not matter here);
 *  - each bar face is cut into square "pixels" so it keeps the PixelFX look.
 *  Colours come from the theme (--accent, --accent-2, --text, --line), so light, dark and every accent work.
 *  With prefers-reduced-motion it is drawn once, still. It stops drawing while off screen or in a hidden tab. */
export default function Voxel3D({ bars = 8, rows = 3, className = '', label = '' }) {
  const ref = useRef(null);
  useEffect(() => {
    const canvas = ref.current;
    const draw = canvas?.getContext('2d');
    if (!draw) return undefined;
    const still = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    let width = 0; let height = 0; let raf = 0; let visible = true;
    let palette = [];
    let line = '#ccd';
    const pointer = { x: 0, y: 0, tx: 0, ty: 0 };
    const t0 = performance.now();

    // colours: let the canvas parse whatever the theme gives (#hex, rgb(), named) and read it back as #rrggbb
    const rgb = (colour, fallback) => {
      draw.fillStyle = fallback; draw.fillStyle = colour || fallback;
      const hex = String(draw.fillStyle);
      if (hex.startsWith('#') && hex.length === 7) return [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
      const m = hex.match(/\d+(\.\d+)?/g);
      return m ? m.slice(0, 3).map(Number) : [80, 100, 255];
    };
    const readColours = () => {
      const css = getComputedStyle(canvas);
      const v = (name) => css.getPropertyValue(name).trim();
      // the PixelFX mark's colours: the accent, then sky and sun (the theme may give its own --accent-2)
      palette = [rgb(v('--accent'), '#3355ff'), rgb(v('--accent-2'), '#22d3ee'), [255, 196, 61]];
      const l = rgb(v('--line'), '#d8dcea');
      line = `rgb(${l.join(' ')})`;
    };
    const shade = ([r, g, b], k, a = 1) => `rgb(${Math.round(Math.min(255, r * k))} ${Math.round(Math.min(255, g * k))} ${Math.round(Math.min(255, b * k))} / ${a})`;

    // the data: rows × bars, each a height in cubes that eases toward its target
    const MAX = 7;
    const series = () => Array.from({ length: rows }, (_, r) => {
      let level = 2 + Math.random() * 2 + (rows - r) * 0.4;
      return Array.from({ length: bars }, () => { level = Math.max(1, Math.min(MAX, level + (Math.random() - 0.4) * 2)); return Math.round(level); });
    });
    let target = series();
    let shown = still ? target.map((row) => row.slice()) : target.map((row) => row.map(() => 0));   // grow from the floor
    let nextChange = 4200;
    const fit = { scale: 0, x: 0, y: 0 };   // eased, so the chart does not jump while the camera swings

    const size = () => {
      const box = canvas.getBoundingClientRect();
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      width = Math.max(1, box.width); height = Math.max(1, box.height);
      canvas.width = Math.round(width * dpr); canvas.height = Math.round(height * dpr);
      draw.setTransform(dpr, 0, 0, dpr, 0, 0);
      readColours();
    };

    // 3D: rotate round Y (yaw), then tip the chart toward the camera round X (pitch), push it away, perspective divide.
    // The camera looks down on the chart: it sits at (-d·cos p·sin y, d·sin p, -d·cos p·cos y) in world space.
    const project = (x, y, z, cam) => {
      const cx = x * cam.cy - z * cam.sy;
      const cz0 = x * cam.sy + z * cam.cy;
      const cy = y * cam.cp + cz0 * cam.sp;
      const cz = -y * cam.sp + cz0 * cam.cp + cam.dist;
      const f = cam.focal / cz;
      return [cam.ox + cx * f, cam.oy - cy * f, cz];
    };

    const quad = (pts, fill, stroke) => {
      draw.beginPath();
      draw.moveTo(pts[0][0], pts[0][1]);
      for (let i = 1; i < 4; i += 1) draw.lineTo(pts[i][0], pts[i][1]);
      draw.closePath();
      draw.fillStyle = fill; draw.fill();
      if (stroke) { draw.strokeStyle = stroke; draw.lineWidth = 1; draw.stroke(); }
    };

    const frame = (now) => {
      raf = 0;
      const t = (now - t0) / 1000;
      // camera
      pointer.x += (pointer.tx - pointer.x) * 0.08;
      pointer.y += (pointer.ty - pointer.y) * 0.08;
      const yaw = (still ? 0.62 : 0.62 + Math.sin(t * 0.35) * 0.32) + pointer.x * 0.55;
      const pitch = 0.5 + pointer.y * 0.18;
      const span = Math.max(bars, rows * 2.2);
      const cam = { cy: Math.cos(yaw), sy: Math.sin(yaw), cp: Math.cos(pitch), sp: Math.sin(pitch), dist: span * 1.7, focal: 1, ox: 0, oy: 0 };
      // fit: project the chart's bounding box with focal 1, then scale and centre it to fill the canvas
      const xs = [-bars / 2, bars / 2]; const ys = [0, MAX * 0.42]; const zs = [-rows / 2 - 0.5, rows / 2 + 0.5];
      let minX = Infinity; let maxX = -Infinity; let minY = Infinity; let maxY = -Infinity;
      for (const x of xs) for (const y of ys) for (const z of zs) {
        const [px, py] = project(x, y, z, cam);
        minX = Math.min(minX, px); maxX = Math.max(maxX, px); minY = Math.min(minY, py); maxY = Math.max(maxY, py);
      }
      const want = Math.min((width * 0.92) / (maxX - minX || 1), (height * 0.9) / (maxY - minY || 1));
      const ease = fit.scale ? 0.12 : 1;
      fit.scale += (want - fit.scale) * ease;
      fit.x += (width / 2 - ((minX + maxX) / 2) * fit.scale - fit.x) * ease;
      fit.y += (height / 2 - ((minY + maxY) / 2) * fit.scale - fit.y) * ease;
      cam.focal = fit.scale; cam.ox = fit.x; cam.oy = fit.y;

      // data easing
      if (!still) {
        if (now - t0 > nextChange) { target = series(); nextChange = now - t0 + 4200; }
        shown = shown.map((row, r) => row.map((h, b) => h + (target[r][b] - h) * 0.06));
      }

      draw.clearRect(0, 0, width, height);

      // the floor: a pixel grid under the chart
      const x0 = -bars / 2; const z0 = -rows / 2;
      draw.lineWidth = 1;
      draw.strokeStyle = line;
      for (let i = 0; i <= bars; i += 1) {
        const a = project(x0 + i, 0, z0 - 0.5, cam); const b = project(x0 + i, 0, z0 + rows + 0.5, cam);
        draw.beginPath(); draw.moveTo(a[0], a[1]); draw.lineTo(b[0], b[1]); draw.stroke();
      }
      for (let j = 0; j <= rows + 1; j += 1) {
        const a = project(x0, 0, z0 - 0.5 + j, cam); const b = project(x0 + bars, 0, z0 - 0.5 + j, cam);
        draw.beginPath(); draw.moveTo(a[0], a[1]); draw.lineTo(b[0], b[1]); draw.stroke();
      }

      // boxes, the farthest first (painter's order)
      const boxes = [];
      for (let r = 0; r < rows; r += 1) {
        for (let b = 0; b < bars; b += 1) {
          const cx = x0 + b + 0.5; const cz = z0 + r + 0.5;
          boxes.push({ r, b, cx, cz, h: Math.max(0.05, shown[r][b] * 0.42), depth: project(cx, 0, cz, cam)[2] });
        }
      }
      boxes.sort((p, q) => q.depth - p.depth);
      const s = 0.36;   // half the width of a bar
      const eye = { x: -cam.dist * cam.cp * cam.sy, z: -cam.dist * cam.cp * cam.cy };
      for (const box of boxes) {
        const colour = palette[box.r % palette.length];
        const { cx, cz, h } = box;
        const P = (x, y, z) => project(cx + x, y, cz + z, cam);
        // the two side faces the camera sees; each face is (corner A, corner B) on the floor, extruded up to h
        const faces = [];
        if (eye.x > cx + s) faces.push([[s, -s], [s, s], 0.8]);
        else if (eye.x < cx - s) faces.push([[-s, s], [-s, -s], 0.8]);
        if (eye.z < cz - s) faces.push([[-s, -s], [s, -s], 0.62]);
        else if (eye.z > cz + s) faces.push([[s, s], [-s, s], 0.62]);
        for (const [[ax, az], [bx, bz], k] of faces) {
          quad([P(ax, 0, az), P(bx, 0, bz), P(bx, h, bz), P(ax, h, az)], shade(colour, k));
          draw.strokeStyle = shade(colour, k * 0.7);
          for (let y = 0.42; y < h - 0.02; y += 0.42) {     // the pixel cuts: one line per cube
            const u = P(ax, y, az); const v = P(bx, y, bz);
            draw.beginPath(); draw.moveTo(u[0], u[1]); draw.lineTo(v[0], v[1]); draw.stroke();
          }
        }
        quad([P(-s, h, -s), P(s, h, -s), P(s, h, s), P(-s, h, s)], shade(colour, 1.2), shade(colour, 0.85));
      }

      if (!still && visible && !document.hidden) raf = requestAnimationFrame(frame);
    };
    const start = () => { if (!raf) raf = requestAnimationFrame(frame); };

    const move = (event) => {
      const box = canvas.getBoundingClientRect();
      pointer.tx = Math.max(-1, Math.min(1, ((event.clientX - box.left) / box.width - 0.5) * 2));
      pointer.ty = Math.max(-1, Math.min(1, ((event.clientY - box.top) / box.height - 0.5) * 2));
      if (still) start();
    };
    const leave = () => { pointer.tx = 0; pointer.ty = 0; };
    const resize = new ResizeObserver(() => { size(); start(); });
    resize.observe(canvas);
    const seen = new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; if (visible) start(); });
    seen.observe(canvas);
    const wake = () => { if (!document.hidden) start(); };
    const theme = new MutationObserver(() => { readColours(); start(); });
    theme.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'style', 'class'] });
    const host = canvas.parentElement || canvas;
    host.addEventListener('pointermove', move);
    host.addEventListener('pointerleave', leave);
    document.addEventListener('visibilitychange', wake);
    size(); start();
    return () => {
      cancelAnimationFrame(raf);
      resize.disconnect(); seen.disconnect(); theme.disconnect();
      host.removeEventListener('pointermove', move);
      host.removeEventListener('pointerleave', leave);
      document.removeEventListener('visibilitychange', wake);
    };
  }, [bars, rows]);
  return <canvas ref={ref} className={`vx3d px-field ${className}`} role={label ? 'img' : undefined} aria-label={label || undefined} aria-hidden={label ? undefined : 'true'} />;
}
