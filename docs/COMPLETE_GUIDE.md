# Analysis — the complete guide

This guide shows every part of Analysis, screen by screen: what each part is for, what every tab and button does, and the features that are easy to miss (for example, the Designer can read a scanned letter with OCR and rebuild it as an editable layout).

All screenshots were taken on a test server with test accounts (`node tests/browser/screenshots.mjs` in `frontend/` takes them again). The only made-up (demo) data is in Analytics, in its Sample dashboards.

## 1. The big picture

Analysis has five parts. You see only the parts your account has a right for.

| Part | What it is for | Who uses it |
|---|---|---|
| **Designer** | Design a report page by page (letters, invoices, statements, certificates, tables) and publish it | Report designers |
| **Report Server** | Run, schedule, deliver and share the published reports and dashboards | Everyone who runs reports |
| **Query** | Look inside your databases (read-only): SQL, MongoDB, builders and diagrams | Analysts, designers |
| **Analytics** | Import data into datasets, relate them, build interactive dashboards, ETL pipelines, Python and machine learning | Analysts, managers |
| **Admin** | Users and rights, API keys, automations, data sources, limits, monitoring, look, logs | Administrators |

The usual path of a report: **Designer** (design it, connect the data) → **Publish** → **Report Server** (run it, schedule it, e-mail or send the file) → people open it from the Server or a website.

The usual path of a dashboard: **Analytics** → import a **dataset** from a data source → relate datasets in the **model** → build a **dashboard** → share it in the Server or embed it in a website.

### Signing in and the navigation bar

Every page is behind the sign-in page. After signing in you land on **Home**. The thin bar at the top holds one button per part (Home, Designer, Server, Query, Analytics, Admin); hover over it and it widens to show the names. On the right are Team chat, Ask AI, the light/dark switch, the theme and your account.

![Home: the greeting, quick actions, one card per part, and what happened lately](screenshots/home.jpg)

**Home** shows what to do next, quick actions (New report, New dashboard, Try a query, Run a report, Ask AI, Team chat, Shortcuts), one card per part with its counts and data sources, your report runs this week, your last steps and your recent work. It fits on one screen.

### Your look: Unikrew, PixelFX, Studio or Bold

The **Look** button next to the light/dark switch holds everything about the look in one menu. On top the **style**:
**Unikrew** (deep navy and warm amber, the default), **PixelFX** (crisp pixels and hard shadows), **Studio** (clean, light
and calm with one strong accent) and **Bold** (heavy type, big round cards, bright flat colours). Below it the **theme**:
ready-made colours, light or dark, an accent colour, the title bar and spacing. Each person picks their own; the choice is
saved with the account and applies on every page and device. *Use the default for everyone* goes back to the look the
administrator chose in Admin → Name & look.

![The Look menu: the four styles, then the themes](screenshots/look.jpg)

### Forgot your password?

**Forgot your password?** under the sign-in form offers three ways, depending on how the server is set up:

1. **A code by e-mail** — give your username or e-mail, a **6-digit code** arrives (it works for 10 minutes and allows 5 tries), type it with a new password.
2. **Ask an administrator** — the request goes to *Admin → Users & rights → Requests*; once approved you get a link to choose a new password. Every request is also e-mailed to the administrators.
3. **Super admin: a recovery code** — one of the 10 one-time codes made in *My account → Recovery codes*. When three or fewer are left you are asked to make new ones. On the server itself there is also a command line reset.

The answer never says whether a username exists, and every attempt is in the audit log.

### Features you have everywhere

- **Team bar**: who else is signed in and where; a warning when someone else has the same report open; a team chat; a notice when your account signs in somewhere else.
- **Ask AI**: ask questions about your reports and data in plain words. It runs on a model your administrator chose (it can be a local model on your own server), it can use only what your rights allow, and it shows which tools it used.
- **Account**: change your name, e-mail, phone and password, make your own API keys and — for a super admin — **recovery codes**. A new password may not be one of your last five; you get an e-mail whenever it changes.
- **Light / dark** and a choice of themes, remembered per browser.
- **Shortcuts**: every part lists its keyboard shortcuts (press **?** or open Shortcuts from Home).

## 2. Designer — design a report

The Designer is where a report is made: its data (data adapter and query), its fields and parameters, and its page layout. It saves to your workspace and publishes to the Server.

### 2.1 The four views

At the top are four views:

- **Design**: the page itself, with the ribbon, the panels and the canvas.
- **Setup**: a guided form for everything that is not the drawing.
- **Preview**: runs the report with real data and shows the result (PDF, Excel, CSV, Word…).
- **Source**: the report definition as text (JSON), for those who prefer to read or paste it.

### 2.2 Setup — the guided steps

![Setup: the steps on top, one question at a time](screenshots/designer-setup.jpg)

Setup walks through the report in steps; grey steps are still empty and a tick shows a finished step. **Guided** asks one question at a time; **All parts** shows every part on one page.

1. **Report details**: name, report ID (made from the name), workspace folder and description.
2. **Data adapter**: which database the data comes from (MongoDB, PostgreSQL, MySQL, SQL Server, Oracle, SQLite, files, Google Sheets, or the Analytics model).
3. **Query**: the SQL or MongoDB query; parameters are written `$P{Name}`.
4. **Fields**: the columns the query returns. The Designer finds missing or misspelled fields and offers the right name.
5. **More data sources** (shown when you turn it on): extra queries for tables, charts and sub-reports inside the report, and relations between them.
6. **Parameters**: what the person running the report is asked (dates, a branch, a customer). Date parameters accept **relative dates**: `{today}`, `{yesterday}`, `{today-7}`, `{today-30}`, `{weekStart}`, `{monthStart}`, `{monthEnd}`, `{prevMonthStart}`, `{prevMonthEnd}`, `{yearStart}`, `{prevYearStart}`, `{prevYearEnd}`. A schedule that runs every month then always uses the right dates.
7. **Layout**: how the page looks; this opens the layout gallery (below).

### 2.3 Design — the ribbon, the panels and the canvas

![Design: the ribbon on top, the panels on the sides and the page in the middle](screenshots/designer-design.jpg)

The screen has:

- **The File menu** (top left, with the report name): New, Open, Save, Save as file (.mrd), Save as JRXML, Publish to the server, Layouts, Save as my layout, **Import design**, and Fonts.
- **The ribbon** with eight tabs (below).
- **Panels**: Files (repository explorer and outline), Palette (elements to drag on the page), Properties (of the selected element). Every panel can be docked, floated or minimised; the layout is remembered.
- **The canvas**: the page with its bands (Title, Page header, Column header, Detail, Column footer, Page footer, Summary, Background). Elements snap to the grid and to guides.
- **Check** (top right): checks the whole report and lists the problems; **Go there** jumps to each one.
- **Search any action** (**Ctrl+K**): the command palette; type what you want ("border", "page size", "publish") and press Enter.

![The command palette (Ctrl+K): every action by name](screenshots/designer-palette.jpg)

**KeyTips**: press **Alt** and letters appear on the ribbon; press a letter to open a tab (H Home, I Insert, O Format, A Arrange, P Page, M Data & Formulas, R Review & Share, W View, F the File menu) and then the letter of a button — no mouse needed.

#### The ribbon tabs

| Tab | What is on it |
|---|---|
| **Home** | Clipboard (paste, cut, copy, duplicate), undo/redo history, font, size, bold/italic/underline, alignment, paragraph, select all |
| **Insert** | Text field, static text, image, rectangle, ellipse, line, break, frame, barcode / QR code, page number, total pages, current date, **data components** (table, crosstab, list, chart, sub-report) and form elements |
| **Format** | Borders, fill, padding, number and date patterns, conditional styles, format painter |
| **Arrange** | Align in the band, distribute, same size, order (bring to front / send back), group, lock |
| **Page** | Page size and orientation, margins, columns, bands, title on its own page, summary on a new page |
| **Data & Formulas** | Data adapters, datasets, fields, parameters, variables, new calculated field, function library, filter expression, sort, check report |
| **Review & Share** | Check report, Preview, **Notes** (sticky notes on the canvas, seen only in the Designer, never printed), Lock, Source, Publish, Save as file (.mrd), JRXML, and the report **Link** (its address for another format) |
| **View** | Zoom, grid, snap, guides, rulers, panels, theme, hide the ribbon |

**The zoom bar** sits in the bottom-right corner of the canvas: zoom out, the zoom % (click: back to 100%), zoom in,
then Grid, Snap, Guides and Rulers, and a pin. While nobody uses it, it shrinks to the zoom % and turns faint; pointing
at it or reaching it with Tab brings it back in full. **Pin** keeps it full. Drag its grip (or press the arrow keys on
the grip) to move it anywhere over the canvas; a double-click on the grip puts it back in the corner. The page always
has room under its last line, so scrolling to the end never leaves the bar on top of your work.

![The zoom bar under an offer letter](screenshots/designer-zoombar.jpg)

![Insert: elements and data components](screenshots/designer-insert.jpg)

![Format: borders, padding and patterns](screenshots/designer-format.jpg)

![Arrange: align, distribute, size and order](screenshots/designer-arrange.jpg)

![Page: size, margins, columns and bands](screenshots/designer-page.jpg)

![Data & Formulas: adapters, datasets, fields, calculated fields and functions](screenshots/designer-data.jpg)

![Review & Share: check, preview, publish](screenshots/designer-review.jpg)

#### Elements and editors

- **Text field**: shows a field, parameter, variable or expression. Double-click to edit it on the canvas.
- **Expression editor**: colours `$F{field}`, `$P{parameter}` and `$V{variable}`, lists the functions (text, number, date, logic) and checks the expression while you type.
- **Pattern dialog**: number and date formats (thousands separator, decimals, currency, percent, `dd/MM/yyyy`…), or your own pattern.
- **Rich text**: bold, italic and colours inside one text.
- **Component wizards**: Table, Crosstab, List and Sub-report are made in a few steps (choose the data, the columns, the totals); the **Table editor** changes columns, headers, footers and groups later.
- **Sub-datasets**: a table or chart can have its own query, with parameters passed from the main report.
- **Variables**: totals, counts, averages per group or per report.
- **Fonts**: upload your own fonts (for example an Urdu font); they are embedded in the PDF.

#### Keyboard shortcuts (Designer)

| Keys | Action |
|---|---|
| Ctrl + S | Save in the workspace |
| Ctrl + Z / Ctrl + Y | Undo / redo |
| Ctrl + C / X / V / D | Copy / cut / paste / duplicate |
| Ctrl + L | Lock or unlock |
| Ctrl + A | Select all in the band |
| Arrow / Shift + arrow / Ctrl + arrow | Move 1 px / 10 px / one grid step |
| Alt while dragging | Move freely (no snapping) |
| Ctrl + + / − / 0 / wheel | Zoom |
| Double-click a ribbon tab | Hide or show the ribbon |
| Double-click a text, Enter, Shift + Enter, Esc | Edit, finish, new line, cancel |
| Ctrl + K | Search any action |

### 2.4 The layout gallery — ready-made pages

![The layout gallery: ready-made layouts by kind, with a large preview](screenshots/designer-gallery.jpg)

**Choose a layout** (Design → All layouts, or Setup → Layout) offers ready-made pages, grouped by kind (Start, Letters, Business, People, School, Cards…):

Blank A4, Blank A4 landscape, Letter, Table report, Form (label : value), Invoice, Fee challan, Account statement, Certificate, Offer letter, Salary slip, Purchase order, ID card (with a QR code), Report card, and Summary with KPIs.

Two more groups: **My layouts** (pages you saved with *File → Save as my layout*) and **Team layouts** (layouts your team shares).

Placeholders in the layouts are plain ("Field 1", "Field 2"); they become your fields when you connect the data.

**Hidden feature — “Do you already have a design?”** When you pick a letter-like layout (letter, certificate, invoice, form…), the Designer first asks whether you already have the design as a PDF, Word file, Illustrator file or a scan. Answer **Yes** and it opens Import design (next section) so the page is rebuilt from your own file instead of the template.

![Choosing Invoice: “Do you already have a design for this letter?”](screenshots/designer-own-design-question.jpg)

### 2.5 Import design — rebuild a PDF, Word file or scan (OCR)

This is one of the strongest features and easy to miss. **File → Import design (PDF, AI, Word, scan)** takes an existing letter, certificate or form and rebuilds it on the page **as it looks**:

- **PDF** and **Illustrator (.ai)**: text, lines, boxes and pictures become separate editable elements in the same place, font and size.
- **Word (.docx)**: turned into a PDF first (by Word on Windows, or LibreOffice) and then rebuilt the same way.
- **Pictures and scans (PNG, JPEG)**: the picture becomes the page background and its **text is read with OCR** (English and numbers). Each piece of text is placed over the picture as an editable text box at the same position.

Two ways to rebuild: **as elements** (everything editable) or **as a picture** with the text on top. A check box decides whether the text is put over the picture as editable boxes.

**Fields are found by themselves.** Write `{{Name}}`, `«Name»`, `<<Name>>` or `$F{Name}` in your file and it becomes the field *Name*. Any other text can be turned into a field later: click it and choose **Make it a field**. Repeating **headers and footers** are detected and put in their own bands, so they print on every page. Multi-page PDFs ask which page to import.

Example: a scanned certificate with `{{StudentName}}`, `{{CourseName}}`, `{{Grade}}` and `{{IssueDate}}` written on it.

![Import design: the scanned certificate chosen](screenshots/designer-import-file.jpg)

![After “Read the file”: the texts read with OCR and the fields found](screenshots/designer-import-result.jpg)

![Applied: the certificate is now an editable layout, the fields are in the report](screenshots/designer-import-applied.jpg)

### 2.6 Preview, Source and files

**Preview** asks the parameters, runs the query and shows the pages. You can download the result as PDF, Excel (XLSX), CSV, Word (DOCX), HTML and more, exactly as the Server will make it.

![Source: the report definition as JSON](screenshots/designer-source.jpg)

**Files.** A report is saved in the workspace (Save, Ctrl+S) and can be downloaded as an **.mrd** file. **.jrxml** files (a common report format) can be opened and saved too, so existing reports can be brought in.

![The File menu](screenshots/designer-filemenu.jpg)

**Publish** sends the report to the Server: choose the folder from a tree, see what changed since the last publish, and the report is live. The status chip next to the name shows *Not saved*, *Saved*, *Published* or *Changed since publish*.

**Hidden helpers in the Designer**

- **Error dialog with “Go there”**: every error explains what is wrong in plain words and jumps to the element or field.
- **Design guide**: a short step list for the first report (what to do next, ticked as you go).
- **Data start**: on an empty report, one click to connect the data or to start from a layout.
- **Field check**: misspelled field names in expressions are found and the right name is offered.

## 3. Report Server — run, schedule, deliver, share

The Server holds the published reports and dashboards in folders. Each person sees only the folders they may open.

![The Server: tabs, the Get started guide, folders and reports](screenshots/server-repo.jpg)

### 3.1 Tabs

- **Repository**: folders, reports and dashboards. Chips filter the list: All, Reports, Dashboards, Scheduled, Failed. A *Running now* strip shows reports being made. Two columns say who **last modified** each item and who **deployed** it (published, uploaded or copied it to the Server), and when; the same is in a report's *Overview*. Moving an item changes neither.
- **Data sources**: the data sources of the Server part.
- **Schedules**: every schedule in one list.
- **Runs**: every run with its status, who ran it, how long it took, and the output file.
- **Logs**: what happened, for administrators.

Buttons: **Add resource** (upload a .mrd, .jrxml or .mdash file), **Export ZIP** (all reports and dashboards of the folders you see), **Refresh**.

**Get started** (can be hidden) lists four steps: make folders, put a report on the server, let a report run by itself, choose who may see and run each folder.

### 3.2 A report's panel

Click a report and its panel opens on the right with tabs: **Run**, **Overview**, **Parameters**, **Data Source**, **Query**, **Schedules**, **Versions** and **History**.

![A report's panel: Run with the format and parameters](screenshots/server-resource.jpg)

**Run** asks the parameters, the format (PDF, XLSX, CSV, DOCX…) and runs it now, or **Run in background** for a big report (you are told when it is ready). A **report link for websites** gives an address that runs the report with given parameters (for people with the *Run reports by URL* right or an API key).

**Right-click** a report, a dashboard or a folder for all its actions: Run, Edit (opens the Designer), Schedule, Parameters, Data source, Open in Designer, Download (.mrd), Copy, Cut, Paste, History, Properties, Delete.

![Right-click menu of a report](screenshots/server-contextmenu.jpg)

### 3.3 Schedules and delivery

A schedule runs a report by itself: every few minutes, daily at a time, weekly on days, or monthly. Each schedule has its parameters (relative dates like `{prevMonthStart}` keep a monthly report right), its format, and where the file goes:

- **E-mail** to people (with a subject and message);
- **SFTP** to another server;
- **HTTP POST** to a web address;
- a **network folder**.

If the file cannot be delivered, the run says why and an alert or automation can tell you.

![A new schedule: when, the parameters, the file and where it goes](screenshots/server-schedules.jpg)

![Runs: every run and its status](screenshots/server-runs.jpg)

### 3.4 Who gets in — permissions

![Permissions of a folder: None, Run, Manage per person, team or role](screenshots/server-permissions.jpg)

Rules are set per folder and hold for everything below it; the nearest rule wins. Each rule gives a person, a team or a role one level: **None** (hidden), **Run** (see and run), or **Manage** (also edit, upload and move). Viewers can only run; designers can manage. Administrators always get in.

### 3.5 Data sources of the Server

![Data sources of the Server](screenshots/server-sources.jpg)

Every part has its own data sources, so a database used for Analytics is not automatically open in the Server. Passwords are stored encrypted on the server and never shown again. Besides databases and files, a **Web API** (another system's JSON addresses) can be a data source: its answers become tables, and a key or password goes over https only. Connection options include **SSH tunnels** and **certificates (TLS)**.

## 4. Query — look inside your data

Query is read-only. Two things need a right of their own: **Create views**, and **Edit data** (one cell of a MongoDB document, `F2`, and only if it still holds what you read). Open a data source with **Open**; only open sources are listed on the left.

![Query: start page with the data sources](screenshots/query-start.jpg)

![Query: a SQL editor with the rows below and the Query helper](screenshots/query.jpg)

### 4.1 SQL databases

- **SQL editor** with colours, completion, snippets per database type, and parameters `$P{Name}`. **Ctrl+Enter** runs the query.
- **SQL builder**: drag tables onto the board, drag a column onto another to join, tick columns, add totals and sorting; the SQL is written for you.
- **Diagram**: the tables and their relations as a schema diagram.
- **Query helper**: drag columns from the result to filter, show or sort, without writing SQL.
- Results as a **grid**, a **tree** or **JSON**; download as **CSV** or **JSON**.
- **Create view** (needs the *Create views* right): save the query as a view in the database.

### 4.2 MongoDB

- **Documents**: browse a collection, page by page, with a filter.
- **Aggregate**: build an aggregation pipeline stage by stage and see the result after each stage.
- **Fields**: a sample of the field names and types in a collection.

### 4.3 The Analytics model

The **Analytics model** is a data source too: write SQL over your Analytics datasets (joined across different databases) in Query, use it in the Designer, or in a report on the Server.

### 4.4 Hand-off and saved queries

- **Use in Designer** / **Use in Analytics**: send the query you wrote to a new report or a new dataset.
- **Saved queries**: keep a query, give it a name, share it with your team.
- Many tabs can be open; **Close all** / close others asks before closing unsaved work.

## 5. Analytics — datasets, model and dashboards

Analytics turns data from your data sources into interactive dashboards. The steps: data source → **dataset** (imported data) → **model** (relations between datasets) → **dashboard** (visuals).

![Analytics start: the contents on the left, the ribbon and the steps](screenshots/analytics-start.jpg)

The left side lists **Dashboards**, **Datasets** and **Queries**, then the tools: Data sources, Model (relationships), ML lab, ETL pipelines, Python scripts and Embed in a website. The ribbon has six tabs: **Home**, **Insert**, **Query**, **Data**, **ETL & Python**, **View**.

**Sample dashboards** (demo data, synthetic) can be added with one click to learn; they live in the *Samples* folder and appear only in Analytics.

### 5.1 Dashboards

![A dashboard from two databases: bars, pie, segment list and more](screenshots/analytics-dashboard.jpg)

Visual types: **Card (KPI)**, **Column**, **Bar**, **Line**, **Area**, **Pie**, **Donut**, **Scatter**, **Table**, **Map**, **ML** (a model's result) and **Slicer** (a list or buttons that filter).

Working with a dashboard:

- **Click to filter**: clicking a bar or a slice filters every other visual. Click again to clear.
- **Hover filter** (turn on in the header): just moving the mouse over a bar filters the others while the mouse is there.
- **Filters pane**: filters for the whole page or one visual, with lists, ranges and dates.
- **ⓘ on each visual**: where its data comes from (data source, dataset, joins) and why a filter does not apply to it.
- **Full screen**, **auto refresh** (every few minutes), **Reload data**, **Download** (.mdash with data, or definitions only).
- **Table links**: a table cell can open a web page, an e-mail, a report or another dashboard with the clicked value.

![Hover filter: the mouse on one branch's bar filters the chart beside it](screenshots/analytics-hover.jpg)

![Filters pane](screenshots/analytics-filters.jpg)

**How old is the data?** Under the dashboard's name, *Data as of 2 hours ago* gives the oldest refresh of the datasets
its visuals read; point at it for each dataset. When a dataset is out of date the line turns into a warning with the
dataset and the reason, and its visuals show **⚠ out of date**. Out of date means: its last refresh failed; or it
refreshes on a schedule and missed it (older than two intervals plus 10 minutes); or, with no schedule, it is older
than the hours an administrator set (`ANALYTICS_STALE_HOURS`, off by default). Each visual's ⓘ shows the last refresh.

![Data as of: the age of the data under the dashboard's name](screenshots/analytics-data-age.jpg)

**Edit** opens the editor: add visuals from the ribbon, drag and resize them on the grid, choose fields, totals and sorting.

![Edit mode: visual types on top, visuals on the grid](screenshots/analytics-edit.jpg)

**Format** (Edit → Fields → Format, or the ribbon's Format tab) styles each visual: colours, shadow, corner radius, border, a small turn, title and legend.

![Format: the title, numbers, order and the visual's own look](screenshots/analytics-look.jpg)

**Theme** (Edit → 🎨 Theme) sets the data colours, the font, the visuals, the page and the filters for every visual at once.
**Undo and redo:** while you edit, `Ctrl+Z` takes a step back and `Ctrl+Y` brings it again, until you save.

![Theme: the colours and fonts of the whole dashboard](screenshots/analytics-theme.jpg)

### 5.2 Datasets

![A dataset: source, columns, data and refresh history](screenshots/analytics-dataset.jpg)

A dataset is data imported from a data source with a query. Its tabs: **Source** (name, folder, data adapter, query language, query), **Columns** (types, names, hidden columns, new calculated columns), **Data** (the rows) and **Refresh history**. A dataset refreshes on a schedule or with **Refresh now**; the administrator sees all imports in Admin → Analytics.

Datasets can also come from files (Excel, CSV, JSON), a Google Sheet, an ETL pipeline or a Python script.

### 5.3 The model — relationships

![The model: datasets as cards, lines for relationships, the list on the right](screenshots/analytics-model.jpg)

The model relates datasets, even from different databases (for example orders in SQL and customers in MongoDB). Drag a column onto the matching column of another dataset to relate them. The model:

- checks the **cardinality** on the real data (one-to-many, one-to-one, many-to-many) and warns when it is wrong;
- **suggests** relationships from matching names and values;
- shows a **relationship table** (with an *Active* check box each), a **model check** and, when two paths are possible, a **path chooser**;
- works as a plain list on a phone.

### 5.4 Queries over the datasets

![Model queries: DAX or SQL over the datasets, or a live query on a database](screenshots/analytics-query.jpg)

The Query tab of Analytics writes queries over the datasets in **DAX** or **SQL** (run in DuckDB), with the tables listed and examples (all rows, top 10, total by a column, filtered, measure with a filter, column of a related table). A query can also run **live** on a database: MongoDB shell, aggregation JSON, Python or JavaScript pipelines, or SQL on PostgreSQL, MySQL, SQL Server or Oracle. A saved query can feed a visual.

### 5.5 ETL pipelines

![A new pipeline: steps on the left, the result and “Load into a dataset”](screenshots/analytics-etl.jpg)

A pipeline takes datasets, cleans, joins and totals them **step by step**, and loads the result as a new dataset. Saved, it runs again on every refresh or on its own schedule (needs the *Pipelines* right).

Steps:

- **Source**: the dataset to start from.
- **Clean**: Filter rows, Choose columns, Remove duplicates, Fill empty, Change type, New column.
- **Combine**: Join (with another dataset), Stack (append), Group & total, Sort.
- **Advanced**: SQL (DuckDB) and Python.

Each step shows its result rows. Blocks and SQL run in DuckDB and can read only the source datasets — no files and no network; a run stops after a time limit, and every run is in the audit log.

### 5.6 Python scripts

![The Python lab: datasets it reads, ready-made steps and the code editor](screenshots/analytics-python.jpg)

Clean, reshape or model data with **pandas**, **scikit-learn** and **scipy**. Pick up to five datasets (the first is `df`, every one is `dfs["name"]`), add ready-made steps (duplicates and blanks, fill missing, …) or write code, **Run** to check the result, and save it as a dataset for dashboards. Needs the *Python scripts* right. Every script runs in its own **separate process** with a time and memory limit, no network, no other programs and no files outside its work folder; on Windows the process may not start any other process, on Linux it can run in a container or a light sandbox. An administrator can also switch scripts off.

### 5.7 ML lab — prediction without code

![The ML lab: records split into groups that are alike](screenshots/analytics-ml.jpg)

Choose a dataset and an analysis; nothing to install and no code:

| Analysis | What it does |
|---|---|
| Linear / Ridge / Polynomial regression | Predict a number from other columns |
| Logistic regression | Predict yes/no or a class |
| Decision tree, Random forest | Predict a number or a class, with the reasons |
| Nearest neighbours (KNN) | Predict from the most similar records |
| Forecast | The next periods of a value over time, with a range |
| Groups (K-means) | Find groups of similar records |
| Unusual records | Find outliers |
| Correlation | Which columns move together |
| Main directions (PCA) | The few directions that explain most of the data |

Each result shows its accuracy in plain words; **what if** lets you change the inputs and see the prediction; **Put it on a dashboard** adds it as an ML visual.

### 5.8 Data sources, import and embed

![Data sources of Analytics](screenshots/analytics-sources.jpg)

- **Data sources**: the Analytics part's own data adapters.
- **Import**: bring in a dashboard file (.mdash) or a **.pbit / .pbix** file — its report part is read in your browser and rebuilt as an Analytics dashboard (visuals, pages and fields).
- **Embed in a website**: a step-by-step guide to show a dashboard on another website with a short-lived token: choose the dashboard, refresh and look, allow the website, then copy the ready code (curl, JavaScript, Python).

![Embed in a website](screenshots/analytics-embed.jpg)

## 6. Admin — the control room

Admin is for administrators. The left side lists the areas; **Overview** shows how the server is doing and what still needs you.

![Admin overview: what is left to do before going live, and how the server is doing](screenshots/admin-overview.jpg)

Overview also shows the **capacity** of the server (reports at once, waiting) and a **production checklist** (adapter passwords, session secret, admin account, HTTPS cookies, API docs, storage, scheduler, e-mail for schedules) with *How to fix* links.

### 6.1 Users & rights

![Users & rights: the accounts and their rights](screenshots/admin-users.jpg)

Tabs: **Accounts**, **Add many**, **Teams**, **Requests**, **Who can open what**.

- Each account has rights as switches: **Admin**, **Designer**, **Query**, **Create views**, **Edit data**, **Ask AI**, **Report Server**, **Analytics**, **Python scripts**, **Pipelines**, **Run reports by URL**. A **super admin** has every right and is the only one who may manage administrators; there can be several. Changing rights signs that user out.
- Buttons per account: name/e-mail/phone, set password, disable, delete. New accounts must choose their own password at the first sign-in.
- **Add many** (bulk users): type rows, paste cells from a spreadsheet or read a CSV; choose the rights for all; **Check** shows problems per row, then **Create**. Generated passwords are shown once, to hand out.
- **Teams**: groups of people, used in folder permissions.
- **Requests**: people who ask for an account on the sign-in page, and people who forgot their password; the administrator approves (a link goes to the person) or refuses. Requests older than the approval window (24 hours by default) expire.
- **Who can open what**: every folder and who may run or manage it, in one table.

![Add many users: typed or pasted rows, rights for all, Check then Create](screenshots/admin-users-bulk.jpg)

![Who can open what](screenshots/admin-users-folders.jpg)

### 6.2 API keys

![API keys: a new key, what it may do and where from](screenshots/admin-apikeys.jpg)

Keys for other applications. Each key has an **owner**, **scopes** (what it may do: run reports, signed links and embedding, Analytics, start flows, the MCP server), the **folders** it may run, the **addresses** it may be used from, an **expiry date** (an e-mail warns before), a **rate per minute** and a **daily quota**. **Rotate** makes a new secret and keeps the old one working for a grace period, so other systems can switch without a break. **Usage** shows calls per day and the last use. Filter by All, Not in use, In use, Disabled, Expired. A key is shown once when made. People with the right can also make their own keys in *My account*.

### 6.3 Automations — webhooks

![Automations: tell another tool when something happens](screenshots/admin-automations.jpg)

Tell another tool (n8n, Zapier, Make or your own server) when something happens: a report ran or failed, a report was published, a schedule could not send its file, an Analytics refresh failed, an alert started. Each call is **signed** with the automation's own secret; the page shows how to check the signature and how to run a report from n8n or Zapier.

### 6.4 Flows — work without code

![A new flow: a trigger and steps](screenshots/admin-flows.jpg)

A flow is a **trigger** and **steps**. Triggers: run by hand, on a schedule, when something happens, or called by another tool (with an API key). Steps: run a report, check a value (go on only when true), e-mail the file, call a webhook. Example: every Monday 08:00 → run *Sales* → if total < target → e-mail the manager.

### 6.5 API & Postman

![API & Postman: connect any website in four steps](screenshots/admin-postman.jpg)

Every API of the server with examples in **curl**, **JavaScript (Node)** and **Python**, and a download of a ready **Postman collection** (with an environment). The four steps: create a key, keep it on the server, send it with each call, get the report.

### 6.6 AI & MCP

![AI & MCP: the model server and what the assistant may look at](screenshots/admin-ai.jpg)

- **Model server**: which AI model Ask AI uses — it can be a local model on your own network, so no data leaves your organisation. Limits per question, time-out, and a test button.
- **What the assistant may look at**: a table of its tools (list reports, describe a report, run a report, list databases, run a read-only query…) and which right each needs. The assistant can only do what the user's rights allow.
- **MCP both ways**: other AI tools can use Analysis as an MCP server (with an API key), and Analysis can use other MCP servers.
- **Changes only after Yes**, and traceable: the assistant only proposes a change, as a card. In the audit log the
  question (`ai.ask`, with each proposal's id), the person's answer (`ai.proposal.yes` or `ai.proposal.no`) and the change
  itself (with `aiProposal`, the same id) can be followed one to the next. Text inside the data that tries to tell the
  assistant what to do is treated as data, and an out-of-date dataset is flagged to it. The administrator's guide
  *AI and data access* explains who sees what and what is sent to the model server.

### 6.7 Data sources

![Data sources of every part](screenshots/admin-datasources.jpg)

All data sources of every part (Designer, Server, Analytics, Query) in one place, with a filter per part, **Test all**, and **New data source**. Each shows its type, which part owns it, whether it is shared with all parts, and how many reports use it.

### 6.8 Analytics (admin)

![Admin → Analytics: imports, schedules, owners, files](screenshots/admin-analytics.jpg)

Imports and their schedules (**Import now**), the **owners** of each dashboard, recent imports, and the files and limits of Analytics storage (records per import, query rows, memory, threads, refresh workers). **Leftover files** that no dataset uses can be removed.

### 6.9 System database

![System database: where the service keeps its own data](screenshots/admin-sysdb.jpg)

Where the service keeps its own data (users, reports, runs, logs): files, SQL Server, PostgreSQL, MySQL/MariaDB, Oracle, SQLite or MongoDB. Test the connection, create the empty tables, **copy the data** across and switch — without losing anything.

### 6.10 Limits

![Limits: reports at once, rows, time, API rate](screenshots/admin-limits.jpg)

Reports at the same time, reports at once per user, waiting places, records in one report, query time limit, background exports, downloads kept, API rate and more. A value saved here **beats the environment setting** and takes effect **without a restart**; *Default* shows the starting value.

### 6.11 Monitoring

![Monitoring: background work, failed runs and alert rules](screenshots/admin-monitoring.jpg)

Background work (automations, flows, API-key webhooks) with workers, running, waiting, done and failed; report runs in the last 15 minutes; **alert rules** (scheduled run failed, dataset refresh failed, failed runs per hour, memory, share of failed reports, requests turned away, **shared rate-limit store down**) and the alert history. The page refreshes every 10 seconds.

### 6.11c Traffic — who is calling

![Traffic: calls a second, and who is calling](screenshots/admin-traffic.jpg)

Calls a second now and at the busiest, and a list of callers: a signed-in person, an API key, a website with an embedded
report, or somebody not signed in, with a mark when it looks like a bot or calls in bulk. **Block** keeps an address out for
a while. The guard refuses by itself: too many wrong keys, too many calls from someone not signed in, or more calls than
the whole server takes. People who are signed in are never refused for what a stranger does. The numbers are in Limits.

### 6.11b Capacity (many people at once)

![Capacity: the instances, how busy they are, and a plan for more people](screenshots/admin-capacity.jpg)

Every **instance** of the service, from the heartbeat it writes every few seconds: its role (*web* answers people, *worker* makes background and scheduled reports, *web + worker* does both), when it was last seen, reports running and waiting, background runs, downloads being made, memory, and whether it sees the **same export folder** as the others. At the top: report places in use across all instances, the shared **queue** of background runs, and which instance holds the **scheduler** (one at a time; another takes over when it stops). **Needs attention** says what is missing (no worker, a folder that is not shared, no secrets key). **Plan**: type how many people are active at once (e.g. 1000) and it says how many web and worker instances, background places, database connections and CPU for sign-ins that needs. An instance that stops without saying so is shown as *stopped*, its unfinished work is marked failed, and Monitoring raises an alert.

Two settings help with **years of data**: on the Report Server, a report with a *from* and *to* date can read **large exports in slices** (a month at a time, into one file), and an Analytics dataset can refresh **only the new records** (incremental), with *Full refresh* to read everything again.

### 6.11a Deployment record (super admins)

Everything needed to run, restore or move the service, filled in by the service itself: version and build, the system database, the **secret settings** (only *set* and a short **fingerprint** — never the value — to compare with the copy in your password manager), data sources, API keys, super admins and their recovery codes, the limits you chose and the latest backups. **Notes** keep what the service cannot know (servers, TLS renewal, where the secrets and backups are kept, the last restore test). **Every start** of the service is listed with what changed since the one before; a changed secret raises a Monitoring alert. **Needs attention** lists what is missing. Download it as **Markdown** or **PDF** and keep it in your password manager — never in e-mail or chat.

### 6.12 Name & look

![Name & look](screenshots/admin-look.jpg)

The product name, logo, colours (accent), light/dark/auto by default, title style and density — for everyone.

### 6.13 Logs

![Logs: service log, report runs, audit log](screenshots/admin-logs.jpg)

**Service log**, **report runs** and **audit log** (sign-ins and changes) with level, search and time filters, auto refresh, and **Download log file**.

## 7. Hidden and advanced features — a checklist

| Where | Feature | How to find it |
|---|---|---|
| Designer | **Import design with OCR**: rebuild a PDF, Word, Illustrator file or a scanned picture as an editable layout | File → Import design |
| Designer | Placeholders `{{Name}}`, `«Name»`, `<<Name>>`, `$F{Name}` become fields; *Make it a field* on any text | Import design, then click a text |
| Designer | “Do you already have a design?” when choosing a letter-like layout | Layout gallery → Letter, Invoice, Certificate… |
| Designer | My layouts and Team layouts | File → Save as my layout |
| Designer | Command palette | Ctrl + K |
| Designer | KeyTips (keyboard letters on the ribbon) | Press Alt |
| Designer | Relative dates in parameters and schedules | `{today-7}`, `{monthStart}`, `{prevMonthEnd}` … |
| Designer | Own fonts (e.g. Urdu) embedded in PDFs | File → Fonts |
| Designer | .jrxml import and export | File menu |
| Designer | Panels dock, float, minimise | Drag a panel's title |
| Server | Report link for websites | Report → Run → Report link |
| Server | Delivery by SFTP, HTTP POST, network folder | Schedule → Delivery |
| Server | Export everything as a ZIP | Repository → Export ZIP |
| Query | SQL builder, schema diagram, Mongo aggregate step by step | Query → open a source |
| Query | Use in Designer / Use in Analytics | Query result toolbar |
| Analytics | Hover filter | Dashboard header |
| Analytics | ⓘ where the data comes from, and why a filter does not apply | Each visual |
| Analytics | Join datasets from different databases | Model |
| Analytics | ETL pipelines, Python, ML lab | Left side / ETL & Python tab |
| Analytics | .pbit / .pbix import | Import |
| Analytics | Embed in a website with a token | Embed in a website |
| Admin | Bulk users from pasted cells or CSV | Users & rights → Add many |
| Admin | Signed webhooks to n8n / Zapier / Make | Automations |
| Admin | Flows without code | Flows |
| Admin | Postman collection download | API & Postman |
| Admin | Local AI model, MCP both ways | AI & MCP |
| Admin | Switch the system database without losing data | System database |
| Admin | Limits without restart | Limits |
| Admin | Deployment record with fingerprints, notes and start history | Deployment record (super admins) |
| Admin | API key rotation with a grace period, daily quota, usage | API keys → a key |
| Everywhere | Super admin recovery codes | My account → Recovery codes |
| Sign-in | 6-digit e-mailed code for a forgotten password | Forgot your password? |
| Everywhere | Team presence and chat, Ask AI, light/dark | Top bar |

## 8. Rights — who can do what

| Right | Gives |
|---|---|
| Admin | The Admin part |
| Designer | The Designer: make and publish reports |
| Query | The Query part (read-only) |
| Create views | Save a query as a database view |
| Edit data | Change one cell of a MongoDB document in Query |
| Ask AI | The AI assistant |
| Report Server | The Server: see and run reports (per folder permissions) |
| Analytics | Analytics: datasets and dashboards |
| Python scripts | The Python lab |
| Pipelines | ETL pipelines |
| Run reports by URL | Report links for websites |
| Super admin | Everything, and managing administrators |

## 9. Glossary

- **Data adapter / data source**: a saved connection to a database or file.
- **Dataset**: data imported into Analytics from a data source.
- **Model**: the relationships between datasets.
- **Band**: a horizontal part of a report page (header, detail, footer…).
- **Field `$F{}`**: a column of the report's data. **Parameter `$P{}`**: a value asked when the report runs. **Variable `$V{}`**: a total or count.
- **Publish**: put a report from the Designer on the Server.
- **Schedule**: a report that runs by itself at set times.
- **.mrd**: a report file. **.mdash**: a dashboard file. **.jrxml**: a common report file type that can be imported.

## 10. Under the hood — safety and speed

- **Every page and every API call needs a sign-in** (or an API key with the right scope). The admin area answers *not found* to people who are not signed in.
- **Staying signed in**: a short-lived sign-in is renewed by itself while you work; the renewing key changes every time, so a stolen old one ends the session.
- **Passwords**: stored only as strong hashes; a new one may not repeat the last five; locked after repeated wrong tries; a notice e-mail on every change.
- **Rate limits** across several servers: when Analysis runs on more than one server, the limits are counted in a shared store so a key cannot get extra calls by hitting another server. If that store stops answering, each server takes **its own share** of the limit (or, if the administrator chose so, refuses calls until it is back) and Monitoring raises an alert.
- **Python scripts** run apart from the service: their own process, limits on time, memory, files and processes, and nothing of the service's settings or secrets. With Docker, a separate **python-runner** service runs every script with no network, a read-only disk and limits on CPU time, memory, output and scripts at once; when the runner or a limit is not available, the script does not run.
- **Measured speed** (one server, 16 CPUs): a visual on a dataset of up to 100 000 records answers in under 15 ms, up to 1 million in under 50 ms, up to 10 million in 12 to 470 ms; the next viewer of the same visual gets it from the cache in 1 to 4 ms. Fifty people opening a 1-million-record dashboard at once: median 1.8 s, no failures. At most a set number of queries run together (`ANALYTICS_QUERIES_AT_ONCE`); the rest wait their turn. Details in *Analytics benchmark*.
- **Rate limits, tested end to end**: a key's own limit, the answer *429* with *Retry-After*, one count shared by every server, and expired or disabled keys stopping at once.
- **Demonstration videos**: `tools/demo_video.py` makes a short recorded clip of every part (Home, Designer, Server, Query, Analytics, Admin) and one of all of them.
- **Faster pages**: the chart library loads only when a page shows a chart, and the map parts only when a chart needs a map, so the first screen opens quicker.
- **Tested on every supported system database**: the automatic tests run against files, SQLite, MongoDB, SQL Server, MySQL, PostgreSQL and (in the build pipeline) Oracle, plus the browser tests.
- **Secret scan** before every change is saved, and security scans in the build pipeline.
