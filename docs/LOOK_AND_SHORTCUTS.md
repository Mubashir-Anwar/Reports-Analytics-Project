# Look, layouts and keyboard shortcuts

## Navigation bar

* The bar rests slim (icons only, 40 px) and opens while the mouse is on it or the keyboard focus is in it
  (Alt + Shift + N, then Tab). It opens over the page; nothing under it moves. On a phone it keeps its menu button.
* **Day / night** is the sun / moon button in the bar (Alt + Shift + D). The **Look** button next to it holds the page
  style and the theme in one menu: the styles on top (Unikrew, PixelFX, Studio, Bold), then the theme (follow the
  system, accent colour, title bar, spacing, high contrast). The Designer no longer has its own light / dark button.

## Styles

* **Unikrew** (the default for a new installation): deep navy and warm amber on a cool paper grey; a navy top bar
  with an amber line under the open page; amber pill buttons with navy text; white cards with soft navy shadows and
  14–28 px corners; small mono chips for labels; things rise in and cards lift on one smooth curve. Night mode turns
  the page navy. Fonts: Plus Jakarta Sans / Inter when installed, else the system's own sans. Written by hand in
  `frontend/src/shared/ui-styles.css`; nothing is downloaded.
* **PixelFX**, **Studio** and **Bold** stay as they were. An admin chooses the default for everyone (Admin → Name &
  look); each person can pick their own in the Look menu.

## Motion (written by hand, no library)

* `frontend/src/shared/Voxel3D.jsx`: a 3D bar chart made of pixels on a canvas, with its own projection. It grows,
  changes its values every few seconds, swings slowly, and turns with the mouse. It is on Home, Query, Analytics, the
  Designer's start page and the sign-in page. Colours come from the theme.
* `frontend/src/shared/motion3d.js`: cards marked `fx-tilt` (or `data-tilt="degrees"`) turn toward the mouse with a
  pixel spotlight; `fx-rise` cards fold into place the first time they are seen.
* Everything stops with the system setting "reduce motion"; the tilt is off on touch screens; the chart stops drawing
  while it is off screen or the tab is hidden.
* Page-to-page 3D transitions were tried and left out: while a page swings in, it does not take clicks.

## Layouts (Designer → File → Layouts)

* Groups: Start, Letters, Business, People, **My layouts** and **Team layouts**; a search box; every card shows a small
  page drawn from the layout's real design; the chosen one floats in 3D on the right. Arrows choose, Enter uses, `/`
  searches, Esc closes; the keys work as soon as the gallery opens, wherever the focus is.
* New layouts: **Offer letter** (a big title, the facts as highlighted "label : value" rows, then the letter),
  **Salary slip**, **Purchase order**, **ID card** (credit-card size with a QR code), **Report card**, **Summary with
  KPIs**. Fields whose names fit (Name, Amount, Qty…) are put in; others are placeholders.
* **Save as my layout** (File menu, or the gallery's "＋ Save this design as a layout"): keeps the page, bands,
  elements, styles, variables and groups — never the data, the query or the data adapter. "Only me" or "Everyone in
  the team" (every Designer user may use it; only the owner changes or deletes it). At most 3 MB and 200 per person.

API (Designer right): `GET /api/designer/layouts` → `{mine, shared}`, `GET /api/designer/layouts/{id}` (with the
design), `POST /api/designer/layouts {name, description, design, team}`, `PUT` and `DELETE /api/designer/layouts/{id}`
(owner only). Stored in the new `report_layouts` table / collection, created on start like the others.

## Keyboard shortcuts

Press **?** on any page for the full list (it includes the page's own keys). Single keys do nothing while typing.

| Keys | What |
|------|------|
| `?` | The shortcut list |
| `/` | The page's search box |
| `g` then `h` `d` `s` `q` `a` `m` | Go to Home, Designer, Server, Query, Analytics, Admin |
| Alt + Shift + D | Day / night |
| Alt + Shift + N | The navigation bar |
| Designer: Alt, then a letter | KeyTips: a letter shows on each ribbon tab and on File; the next key picks it |
| Designer: Alt + Shift + H I O A P M R W | Home, Insert, Format, Arrange, Page, Data & Formulas, Review & Share, View |
| Designer: Alt + Shift + F / C | File menu / Check report |
| Designer: Alt + Shift + 1 … 4 | Design, Setup, Preview, Source |

The Designer's editing keys (Ctrl + Z, Ctrl + D, arrows…), Query's Ctrl + Enter, Analytics' Ctrl + S and Server's
Ctrl + C / X / V are listed under their page in the same list.
