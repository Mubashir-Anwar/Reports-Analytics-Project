# Design testing — 2026-12-02

A check of every screen's look: the 3D style, light and dark mode, phone width, and whether the style is the same everywhere.
Run on a scratch server (port 8781) with the demo data, at 1440 × 900 and at 375 × 812 (phone).
A small script on each page counted the 3D effects and looked for low contrast, text that runs past its box and anything wider than the screen.

## 1. Where the 3D style was used (before the fixes)

The 3D style described here (cards that tilt toward the pointer and fold into place) was removed in round 16: it displaced cards under the mouse. What is left is `Voxel3D.jsx` (the pixel chart, standing still) and `shared/motion3d.css` (dialogs fade in).

| Screen | Turning cards | Fold-up | 3D pixel chart | Verdict |
|---|---|---|---|---|
| Home | 4 | – | 1 | ✔ 3D |
| Designer → Setup | – | – | – | ✘ flat |
| Designer → Design (canvas) | – | – | only on the empty start page | ✘ page and layout cards flat |
| Designer → Preview | – | – | – | ✘ flat |
| Analytics start | 8 | 4 | 1 | ✔ 3D |
| Analytics → dashboard | – | – | – | ✘ flat |
| Analytics → dataset, model | – | – | – | ✘ flat |
| Query start | – (cards only lift) | – | 1 | ½ |
| Query → results, builder, diagram | – | – | – | ✘ flat |
| Report Server | 4 (report cards) | – | – | ½ |
| Admin (every tab) | – | – | – | ✘ flat |
| Dialogs (all apps) | – | – | – | ✘ flat |

**3D is fully there on 2 of 14 screens.** That is why it still "feels the same": the screens people work in all day are flat.

## 2. Problems found (before the fixes)

| # | Where | Problem | Picture |
|---|---|---|---|
| D1 | Designer, Analytics, Query, Admin | The 3D style is missing (table above). | 02, 03, 04, 05, 07, 08 |
| D2 | Analytics side list | A long name runs straight into its count with no gap: "Branches and produ5 visuals", "Monthly target18 rows". | 05 |
| D3 | Every app | Two card styles are mixed. Some cards have a hard black border with a pixel offset shadow (hero cards, Query source cards, Setup step card). Others are soft and rounded (Home app cards, Admin, Server, Analytics tiles). Corner sizes in use: 0, 4, 8 and 10 px. | 01, 02, 07, 08 |
| D4 | Every app | Main buttons are pills in Analytics, Query, Server and Admin, but 8 px squares in the Designer and on Home. | 01, 02 |
| D5 | Same page | Headings use two fonts on one page (Plus Jakarta Sans and Inter). | – |
| D6 | Analytics → Model | The grey "8 rows · 4 columns" / source line on each table card has a contrast of 3.3 : 1. Text needs at least 4.5 : 1. | 06 |
| D7 | Phone: Designer | The toolbar takes about 230 of 812 px, the report name shrinks to "Ne…", and the sticky Back / Skip bar covers the next field. | 09 |
| D8 | Phone: Query | Only the data source list shows; the start page and the editor are hidden until the list is closed. | 10 |
| D9 | Phone: Analytics | A dashboard opens below the full dashboard and dataset list, so you have to scroll to find it. | 11 |
| D10 | Designer → Preview | Choosing a layout that needs data (Invoice) and pressing Preview shows a red "Preview failed" box. It should say kindly that data is needed first. | 04 |
| D11 | Query | Double-clicking a table opens it in two tabs. | 07 |
| D12 | Small text | The ribbon group labels (Clipboard, Font…) are 10 px, and the ETL/Py marks are 9.5 px. | 03 |

## 3. What is fine

- No page scrolls sideways at phone width (all 9 pages checked).
- Dark mode is readable everywhere. The charts, the Server and Admin all keep their contrast.
- The Home page and the Analytics start page look right in light, dark and phone width.

## 4. What was fixed (same day)

| # | Fix | Where in the code | Picture after |
|---|---|---|---|
| D1 | One 3D layer for every app (details below). | `shared/motion3d.js` (`AUTO_TILT`, `AUTO_RISE`), `shared/motion3d.css` | after-01, after-02, after-04, after-08 |
| D2 | Long names end in "…", with a 10 px gap before the count; the full name is in the tooltip. | `analytics/AnalyticsApp.jsx` (`.bi-name`), `analytics.css` | after-01 |
| D3 | One corner size: cards and buttons 4 px (`--radius`), dialogs 6 px (`--radius-lg`). The soft blurred card shadow is now a hard 4 px pixel shadow (`--shadow`). | `shared/theme.css`, `shared/pixelfx.css` | after-08 |
| D4 | Main buttons have the same square 4 px corners in every app (they were pills in Analytics, Query, Server, Admin and Home). Tabs and filter chips stay round. | `styles.css`, `admin-new.css`, `analytics.css`, `server-new.css`, `query.css`, `home.css` | after-01 |
| D5 | Every `h1`–`h3` uses the heading font. Both fonts fall back to the same system font today (neither is bundled), so this mostly removes a future mismatch. | `shared/theme.css` | – |
| D6 | Not a real problem. The check script could not read colours written as `color(srgb …)`. Measured by hand, the line is 5.3 : 1 in light mode and 6.2 : 1 in dark mode. | – | – |
| D7 | Phone Designer: two rows instead of three (143 → 94 px). The report name and the quick buttons share the first row; Design / Setup / Preview / Source and Find share the second. | `ribbon.css` | after-05 |
| D8 | Phone Query opens on its page; the data source list is behind ☰. | `query/QueryApp.jsx` | after-07 |
| D9 | Phone Analytics: what you open comes first, and the list follows it. | `AnalyticsApp.jsx` (`has-open`), `analytics.css` | after-06 |
| D10 | Preview says "This layout needs data first", with the three steps to fix it, instead of "Preview failed". | `Preview.jsx`, `errorHelp.js` | after-03 |
| D11 | A table opens once: a second click or a double-click goes to its tab. | `query/QueryApp.jsx` (`openTab`) | after-04 |
| D12 | Ribbon group labels, the ETL/Py marks, counts, Query chips and the slim footer are now 11 px. | `ribbon.css`, `analytics.css`, `query.css`, `site-footer.css` | – |

**The 3D layer (D1)** works by the existing class names, so a new screen gets it without adding classes. Each part is hand-written CSS and a few lines of JavaScript; there is no package.

- **Cards turn toward the pointer.** This covers dashboard visuals (not while you arrange them), the Analytics start cards, Query source cards, the Designer start cards and layout gallery, Home, Server cards, and Admin tiles and cards.
  - Big cards turn less: a 900 px chart turns about 3°, a small card up to 9°.
  - A card does not turn while a mouse button is held or a field inside it is in use. Cards with form fields never turn.
  - At rest a card has no 3D transform, so menus and tooltips are never covered.
- **Panels fold up into place the first time they are seen.** This covers dashboard visuals, model tables, Admin and Server cards, Query source cards and the Setup steps.
- **The report page and the Preview have depth.** The page on the Design canvas and the filled report in Preview lie on layered pixel shadows and fold down onto the desk when they first appear. Once there they are flat, so the canvas measurements are unchanged.
- **Dialogs open with a short 3D fold-in.** Dialogs that already had their own entry animation keep it.
- **Reduced motion and touch.** Everything stops with "reduce motion"; on touch screens there is no turning.

Checked after the change:
- the browser test suite passed (39/39);
- every screen was looked at again on the scratch server, at 1440 × 900 and 375 × 812.

## 5. The fixes as first proposed

1. **One 3D layer for every app (D1).**
   - Cards everywhere turn gently toward the pointer: dashboard visuals, Query source cards, Admin cards and the layout gallery. The turn is small (3–4°) on cards you click inside, such as charts.
   - Panels fold up into place the first time they show.
   - The report page on the Design canvas and in Preview becomes a sheet of paper lying in 3D: a deep pixel shadow and a slight tilt while it is idle, flat again while you edit.
   - Dialogs open with a short 3D fold-in.
   - All of this stays hand-written CSS (no package), and it is all off for people who ask for reduced motion.
2. **One card and button style (D3–D5).** One set of style values in the shared stylesheet:
   - the PixelFX card: hard border, pixel offset shadow, one corner size;
   - one shape for main buttons;
   - one heading font.
3. **Small fixes:**
   - a gap and "…" for long names in the Analytics list (D2);
   - stronger grey text in the model (D6);
   - a smaller Designer toolbar on phones (D7);
   - on phones, Query opens on its start page (D8) and a dashboard opens on top (D9);
   - a kind "add data first" message in Preview (D10);
   - one tab per table on double-click (D11);
   - at least 11 px for the small labels (D12).
