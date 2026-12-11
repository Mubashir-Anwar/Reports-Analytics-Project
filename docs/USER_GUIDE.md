# User guide — what Analysis does, where and why

**Analysis** turns the data in your own databases and files into **reports** (fixed pages: PDF, Excel, CSV) and
**dashboards** (interactive pages you point at, click and filter). It runs in the browser. Everything is behind a
sign-in, and each person sees only the parts their account has a right to.

This guide is for the people who use the product. The parts are explained in the order the work flows: data comes
in, is looked at, is made into something, and goes out. For how each part is built, see
[TECHNICAL_GUIDE.md](TECHNICAL_GUIDE.md).

```text
 Data sources ──► Query ──► Designer  ──► Server ──► people, e-mail, websites, other tools
 (databases,      (look,    (reports)     (run, schedule,
  files, sheets)   try)     Analytics     share, permissions)
                            (dashboards)
            Admin: users, rights, shared data sources, keys, monitoring — around all of it
```

---

## 1. Signing in and the Home page

**Where:** `/login`, then `/home`.

**Why:** Home is the one place that says what *you* can do here, what you did lately, and where you left off. It
fits on one screen: no scrolling on a laptop or larger.

**Signing in.** A wrong username and a wrong password get the same message, so nobody can find out which names
exist. The message says how many tries are left before the name is locked for a while.

**No account yet?** Under **First time here?** press **Request an account**: your name, a username, your e-mail,
the parts you need, a short note and the password you want. An administrator looks at it, may change the parts, and
approves or rejects it. Once approved, sign in with the username and password you chose. (An administrator can
turn requests off; then the page says to ask the administrator.)

| On Home | What it is for |
|---|---|
| Greeting | Hello, with your name. |
| **＋ Add your data** | Connect a database, upload Excel, CSV or JSON, or link a Google Sheet. It first asks which part the data is for. |
| **Quick actions** | One click to a new report, a new dashboard, a query, running a report, Ask AI, Team chat and the keyboard shortcuts. You only see the ones your rights allow. |
| **Part cards** | One card per part you may open (Designer, Analytics, Query, Server): a line of numbers, its data sources (or *No data source* with Connect), **Open →** and a few links. "Last used" marks the part you opened last. |
| **This week** | A small bar chart of your report runs in the last 7 days; failed runs are marked. |
| **Your last steps** | What you did lately (saved, published, ran…). |
| **Recent work** | Your latest reports and dashboards. |
| Administration (admins only) | Users, failed runs and links to Users, Logs and Admin. |

The first sign-in with a temporary password asks you to choose your own. On a new installation the setup admin
account works for 24 hours; create your own administrator from the banner on Home.

![Home: Add your data and quick actions on top, one card per part, and this week's runs, your last steps and recent work on the right](screenshots/home.jpg)

### Step by step: your first day

1. Open the address your administrator gave you and sign in. If it asks for a new password, choose one of at least
   8 characters.
   No account? Press **Request an account** and wait for an administrator's approval.
2. On Home, press **＋ Add your data** and pick the part you will work in (or press **Connect** on that part's card).
3. Pick the kind of database or file, fill in the address, press **Test**, then **Save**. On the first connect it
   asks which other parts should get it too.
4. Come back to Home (the house icon, or `g` then `h`). The part's card now lists the data source.
5. Press `?` on any page to see its keyboard shortcuts.

## 2. The navigation bar (on every page)

- **Icons** for each part. Move the mouse onto the bar and it opens a little: each icon shows its name under it.
  Nothing on the page moves when it opens. Away from the bar, it closes again.
- On the right: **Team chat**, **Ask AI**, **Day / night**, **Look**, and your account (password, sign out).
- **Look** is one menu for how the product looks. On top, the **style**: **Unikrew** (the default: deep navy and warm
  amber, rounded buttons, soft shadows and gentle motion), **PixelFX** (crisp pixels and hard shadows), **Studio**
  (clean, light, one strong accent) or **Bold** (heavy type, big round cards, bright flat colours). Below it, the
  **theme**: ready-made themes, light / dark / automatic, an accent colour, the title bar, spacing and high
  contrast. Both work together, are saved with your account and follow you to every page and device; *Use the
  default for everyone* goes back to the administrator's choice.
- **Full screen** (Designer, Query, Analytics): the small button at the bottom right hides the bar so the work
  fills the screen. A note says *Press Esc to exit full screen*; `Esc` brings the bar back (an open dialog closes
  first).
- **Keyboard:** `?` lists every shortcut of the page you are on; `g` then a letter goes to a part; `/` jumps to the
  search box; `Alt+Shift+D` switches day and night.

### Team chat

Talk with the people signed in at the same time. The panel opens above the page (it is never hidden behind the
bar). Shows who is online.

### Ask AI

Ask a question about your data in plain words. It answers only from what **your** rights let you read, using a model
the administrator set up on your own server. Needs the **Ask AI** right.

It never changes anything by itself: a change comes as a card, and only **Yes** carries it out, with your rights.
The audit log keeps the question, your Yes or No and the change, linked by one id, so an administrator can follow
each one. Text inside the data is read as data, never as an order, and out-of-date data is flagged.

## 3. Data sources — where the data comes from

**Where:** in each part (Designer Setup, Analytics → Sources, Query → Sources, Server → Sources), and for everyone in
Admin → Data sources.

**Why:** the product **reads** your data (the two exceptions need their own rights: *Create views* and *Edit data*, in
Query). Each part keeps its own data sources, so a
dashboard builder and a report designer do not get in each other's way.

- **Yours alone:** a data source you add is seen only by you. Others don't see it until an administrator ticks
  **Share with everyone**. Only you (or an administrator) can change or delete it.
- **More than one part:** the first time you connect, tick the other parts that should get it. Later, **Use in…**
  in the list copies it to another part, so you never type it again.
- **Edit** changes a saved data source. The wizard's **Back**, **Next** and **Cancel** always stay in view.

What can be connected: MongoDB, PostgreSQL, MySQL, MariaDB, SQL Server, Oracle, Snowflake, ClickHouse,
Elasticsearch, Redis, SQLite, DuckDB, files (Excel, CSV, JSON, Parquet), Google Sheets and a **Web API** (another
system's JSON addresses, read into tables; a key or password goes over https only). Passwords are kept on the
server and never shown again ("URL saved").

## 4. Query — look before you build

**Where:** `/query` (right: **Query**).

**Why:** to see what is in a database and test a question before it goes into a report or a dashboard.

- Open a data source and browse its tables or collections.
- Write a query (SQL, or a MongoDB pipeline), run it, see rows or documents. It is always read-only.
- With the **Edit data** right, one cell of a MongoDB document can be changed (`F2`), and only if it still holds what
  you read.
- Join tables from **two different** data sources through the Analytics model.
- Save a query and reuse it in a report or a dataset.
- **Create view** (right: **Create views**): turn a query into a view in the database itself, after a confirm step.
- Several queries in tabs; closing changed tabs asks first (Save, Don't save, Close all).
- **Join datasets**, **Builder** (drag tables, join them, pick columns) and **Diagram** write the SQL for you.
- The **Query helper** beside the result: drag a column or a value into *Where* to filter by it.
- Results as a grid, a tree or JSON; download them as CSV or JSON.
- The side panel can be made wider or narrower by dragging its edge; **Full screen** gives the query all the room.

![Query: the data sources on the left, the SQL on top, the rows below with the Query helper](screenshots/query.jpg)

### Step by step: try a query

1. Open **Query**. On the left, press **Open** and pick a data source (or **＋ New** to add one).
2. The tables or collections appear in a tree. Click a table's name: its first rows open in a new tab.
3. Change the SQL (or the pipeline) and press **Run** (or `Ctrl+Enter`). Choose how many rows in **Rows**.
4. Narrow the result: drag a column or a value from the grid into the **Query helper**'s *Where*.
5. Keep it with **Save query**; it shows under **★ Saved queries** and in the Designer and Analytics.
6. With the **Create views** right, **Create view** makes it a view in the database, after you confirm.
7. Done? **Disconnect** (or **Disconnect all**) closes the data source again.

## 5. Designer — make a report

**Where:** `/designer` (right: **Designer**).

**Why:** for documents that must look the same every time: invoices, statements, letters, lists, offer letters.

- **Setup:** the report's details, its parameters, the data source and the query, the fields, other data sources
  joined in, and the layout.
- **Design:** the page in bands (title, page header, detail rows, group headers and footers, summary). Drop text,
  fields, images, tables, charts and barcodes on it. Layout gallery with ready layouts; your team's own layouts.
- **Preview:** the real report with real data, as PDF, Excel or CSV.
- **Publish** to a folder on the Server, so others can run it.
- Opens `.jrxml` report files; before importing it lists what will be converted and what is left out.
- The ribbon works with the keyboard: press `Alt` to see a letter on every tab and button.
- **Check** lists every problem the designer can find before you publish. `Ctrl+K` finds any action by name.
- **The zoom bar** (bottom right of the page): zoom out, the zoom % (click: back to 100%), zoom in, Grid, Snap,
  Guides, Rulers and a pin. Unused, it shrinks and turns faint; pointing at it or reaching it with Tab brings it back.
  **Pin** keeps it full; drag its grip (or use the arrow keys on it) to move it, double-click the grip to put it back.
  The page always has room under its last line, so the bar never covers your work.
- **Side panels:** drag the grip on a panel's edge to make it wider or narrower, or click the grip and use `←` / `→`
  (`Shift` for bigger steps).
- **Esc** closes the *Dataset and Query* dialog and the layout gallery. In the gallery, `←` `→` move, `Enter`
  opens, `/` searches, as soon as it opens.

The four views at the top:

| View | What you do there |
|---|---|
| **Setup** | Five steps in the order you fill them, each grey until done and ✓ after: 1. Report details (name, ID, folder), 2. Parameters, 3. Data & query (the data adapter, the query language, the collection and the query in one place), 4. Fields, 5. Layout. Tick **More data sources** to join other databases in. **Guided** shows one step at a time; **All parts** shows them all. |
| **Design** | The page itself: the ribbon (Home, Insert, Format, Arrange, Page, Data & Formulas, Review & Share, View), the Palette of elements, the Outline of bands and the Properties of what is selected. |
| **Preview** | The report filled with real data. |
| **Source** | The report's definition as text, for those who want to see it. |

![Designer → Setup: the five steps, one at a time, in the order you fill them](screenshots/designer-setup.jpg)

![Designer: the layout gallery for a new page](screenshots/designer-gallery.jpg)

### Step by step: your first report

1. Open **Designer**. A new report opens in **Design** with the layout gallery: pick one (Invoice, Statement,
   Certificate, Form…) or start empty. `Ctrl+Z` undoes anything.
2. Go to **Setup → 1. Report details**: give it a name; the ID is made from the name.
3. **2. Parameters:** add what the person running it chooses (a date, a branch). Use them in the query as `$P{Name}`.
4. **3. Data & query:** pick the data source (or **＋ Connect a database**), then write the query or pick a saved
   one. Without a data source, the report prints once as a page of fixed text (fine for a letter or a certificate).
5. **4. Fields** reads the columns from the query and from the data itself, so a field the query does not name is
   found too.
6. Back in **Design**, drag fields from the Palette or the Outline onto the bands. Group rows, add totals in the
   group footer and the summary.
7. **Preview** shows it with real data. Fix what **Check** lists.
8. **Save** keeps it in your workspace; **Publish** copies it to a folder on the Server for others.

### Dates in a report

A *from* and *to* date pair works the way people expect:

- The **start date** begins at 00:00:00 of that day.
- The **end date** takes the whole day, up to 23:59:59. If the end date is **today**, it goes up to now.
- Untick **Include the whole end day** (Parameters → ⚙ More) to stop at 00:00 of the end day instead.
- The end date may not be before the start date; the same day is fine. When running the report, the date pickers
  do not offer a wrong day, and **Run** waits until the dates make sense.

## 6. Analytics — dashboards

**Where:** `/analytics` (right: **Analytics**; making datasets also needs Designer or Admin).

**Why:** to explore numbers: compare, slice, follow a trend, find what stands out.

- **Datasets:** the result of a query, kept in a fast column store so dashboards answer at once.
- **Model:** how datasets relate (customer ↔ orders), even across different databases. A filter on one dataset
  then reaches the others.
- **Dashboards:** a grid of visuals — bar, line, pie, table, card, map, slicer and more.

![A dashboard: the contents on the left (dashboards, datasets, queries), the header buttons and the visuals](screenshots/analytics-dashboard.jpg)

### Step by step: your first dashboard

1. Open **Analytics → Sources** and add a data source (or use one an administrator shared).
2. Under **Datasets**, press **＋ New**: pick the data source, write or pick the query, and import it. The dataset
   shows its rows and size. A refresh can run by itself on a schedule.
3. Two or more datasets? Open **Model** and say which columns match (for example `Orders.CustomerId` =
   `Customers.CustomerId`). Now one visual can use both.
4. Under **Dashboards**, press **＋ New**, then **Edit**.
5. Add a visual and press its **Fields**. The edit pane on the right has three tabs: **Build** (type, dataset, wells, filters, links),
   **Format** (numbers, order, labels and the visual's own look) and **Theme** (the whole dashboard).
6. In **Build**, drag fields into the wells: what to group by, what to add up.
7. Move and resize visuals on the grid; **Format** has shadows, corners and turns (see below). `Ctrl+Z` takes a step
   back, `Ctrl+Y` brings it again, until you save.
8. **🎨 Theme** (or the Theme tab) sets the look of every visual at once (see below).
9. **Save the dashboard**. To share it, publish it to a folder on the Server; folder permissions decide who sees it.

### Exploring a dashboard

| You do | What happens |
|---|---|
| **Click** a bar, slice or row | Every other visual shows only that value. Click again to clear it. |
| **Point** at a bar, slice or row (Hover filter on) | Every other visual follows the mouse in real time and shows only that value; move away and they come back. Turn it off with **◎ Hover filter** in the dashboard's header. |
| Use a **slicer** | Pick values; every visual follows. |
| Open **⛃ Filters** | The Filters pane: add as many filters as you need, on any column of the dashboard's datasets. Each one is a **list** of values with search, *Select all* and *Not these*; a **range** (numbers and dates: from, to); or **text** (contains, starts with, is, is not). The number on the button counts the filters in use. They are yours alone and stay in this browser. |
| **Full screen** | The dashboard fills the screen; `Esc` brings it back. |
| **Download** | One `.mdash` file, with its data or definitions only. |
| Read **Data as of …** under the name | How old the data is: the oldest refresh among the dashboard's datasets; point at it for each one. If a dataset is out of date (its refresh failed, it missed its schedule, or it is older than the hours an administrator set) the line becomes a warning and its visuals show **⚠ out of date**. |

![Hover filter: the mouse is on one branch's bar, so the chart beside it shows only that branch](screenshots/analytics-hover.jpg)

**Click or point?** A click *stays* until you click again: use it to dig into one value. Pointing is for a quick
look: move along the bars and watch the other visuals change. When a visual is clicked, pointing at it does nothing,
so the click is never lost. The dashboard asks the data only once per value; going back over a bar shows the answer
at once. **Reload** always asks again.

### Step by step: the Filters pane

1. Press **⛃ Filters** in the dashboard's header. The pane opens on the right (on a tablet, above the visuals).
2. Press **＋ Add a filter** and choose a column; columns are grouped by dataset.
3. Choose how to filter:
   - **List:** tick values. *Search* narrows a long list; *Select all* ticks what is shown; *Not these* keeps
     everything except the ticked values. Each value shows how many rows have it.
   - **Range** (numbers and dates): fill *From*, *To*, or both.
   - **Text:** *contains*, *starts with*, *is* or *is not*, and the text.
4. Add as many filters as you need. All of them apply together, on every visual. The list of one filter only shows
   values still possible under the others.
5. The card's header says what the filter does now ("Karachi, Lahore", "≥ 1000"). **✕** removes one filter,
   **Clear all** empties all of them, and the pane remembers them for the next visit in this browser.

![The Filters pane with City = Karachi, Lahore: every visual on the left shows only those two cities](screenshots/analytics-filters.jpg)

### The dashboard's theme

In **Edit**, press **🎨 Theme**. It changes every visual of this dashboard at once:

- **Colours of the data:** the standard colours or your own list (up to 8).
- **Text:** the font (sans, serif, mono, rounded), the colour and the size of the titles.
- **Visuals:** background, border, corners, shadow and the space between them.
- **Page:** the dashboard's background.
- **Filters pane** and **filter cards:** their colours.

The theme is saved with the dashboard, so everyone who opens it sees the same. A visual's own **Format** settings
still win over the theme.

![🎨 Theme: the colours of the data, then Text, Visuals, Page and the filters, for the whole dashboard](screenshots/analytics-theme.jpg)

### The look of a visual

In **Edit**, press **Fields** on a visual, then **Format → Visual look**:

- **Shadow:** none, soft, medium, strong, hard (an offset block) or the theme's, in any colour.
- **Corners:** square to round (0–28 px).
- **Turn:** rotate the visual (−180° to 180°) for a playful layout.
- **Background:** the theme's, see-through, or any colour; border on or off.
- **Lock place and size:** the visual can no longer be dragged or resized by mistake.
- **Hide on phones:** leave it out on a small screen.
- **Back to the theme's look** undoes all of it.

The look is saved with the dashboard, so everyone who opens it sees the same.

![Edit → Fields → Format: numbers, order and labels, and the visual's own look (shadow, corners, background, turn)](screenshots/analytics-look.jpg)

### More room

The list on the left (dashboards, datasets, queries) can be made wider by dragging its edge, or hidden with the
**‹** button beside it (**›** brings it back; the choice is remembered). **Full screen** at the bottom right hides
the navigation bar too.

### Any screen size

On a wide screen the dashboard keeps your layout. On a tablet visuals go two by two (wide ones keep the whole row),
and the Filters pane moves above them. On a phone every visual takes the full width, turned visuals stand straight,
and visuals marked *Hide on phones* are left out.

### Also in Analytics

Maps, the **ML lab** (predictions), Python scripts (right: Python scripts), pipelines that prepare data (right:
Pipelines), embedding a dashboard on a website, and importing `.pbit` / `.pbix` dashboard files.

## 7. Server — run, schedule and share

**Where:** `/server` (right: **Report Server**).

**Why:** what was published must reach people: on demand, on a schedule, and only for those allowed.

- Folders of reports and dashboards, with **permissions per folder**.
- **Run** a report with its parameters, as PDF, Excel or CSV.
- **Schedules:** run every day, week or month and send the result.
- **Versions:** every publish is kept; go back to an older one.
- **Who and when:** the list shows who **last modified** each report or dashboard and who **deployed** it, with the dates.
- Export a folder as a ZIP.
- People without other rights can run reports by a link (right: **Run reports by URL**).

The tabs: **Repository** (folders, reports and dashboards), **Data sources** (the Server's own), **Schedules**,
**Runs** (every run, who, when, how long, the file) and **Logs**. **Add Resource** uploads a report file
(`.mrd`, `.jrxml`) or a dashboard; **Export ZIP** saves everything. Right-click a report, dashboard or folder for its
actions. The **Get started** guide at the top shows what is still to do.

![The Server: the tabs, the Get started guide and the repository](screenshots/server-repo.jpg)

### Step by step: run a report every morning

1. Make a folder (**＋ Folder**), for example *Finance / Monthly*.
2. Publish the report from the Designer into it (or **Add Resource** to upload the file).
3. Click the report: **Run** it once now to check it, with its parameters, as PDF, Excel or CSV.
4. **Schedules → New**: choose the report, the time (every day at 08:00, every Monday, the month end…), the
   format, the parameter values, and where it goes (e-mail, and other places your administrator allowed).
5. **Permissions** on the folder: who may see it and who may run it.
6. **Runs** shows each run; a failed one says why.

## 8. Admin — keep it all in order

**Where:** `/admin` (right: **Admin**; managing administrators needs a super admin).

| Tab | What it is for |
|---|---|
| Overview | The state of the service at a glance. |
| Users & rights | Add people (one by one, or many at once from pasted cells), give each the rights they need, lock or reset. **Requests** lists account requests from the sign-in page and forgotten-password requests. |
| API keys | Let other systems run reports: folders, allowed addresses, expiry, rate limit. |
| Automations | Send a signed message to another tool when something happens (a report ran, failed, was published). |
| Flows | Several steps in a row: run a report, check a value, send an e-mail, call a webhook. |
| API & Postman | The whole API to try or import. |
| AI & MCP | The model Ask AI uses, and the outside MCP servers each right may use. |
| Data sources | Every data source of every part; share one with all parts. |
| Analytics | Storage and limits of the datasets. |
| System database | Where the product keeps its own records; backups. |
| Monitoring, Logs | Health checks, alerts and runs; the audit trail. |
| Traffic | Who is calling the server, how often, and who is refused. A person, an API key, a website or a bot each show as what they are; an address can be blocked for a while. |
| Capacity | The instances that run, how busy they are, and how many you need for a number of people. |
| Limits | Sizes, time-outs, sign-in tries and calls a second. |
| Deployment record | Version, settings and secrets (as fingerprints only), to rebuild the server (super admins). |
| Name & look | The product name, logo and colours. |

![Admin → Overview: the control room, with what is left to do before going live](screenshots/admin-overview.jpg)

### Step by step: add the team

1. **Admin → Users & rights → Add**. One person: a name, a temporary password, and the rights they need.
2. Many people at once: copy the rows from a spreadsheet (name, rights…) and paste them; check the list and add.
3. Each person signs in with the temporary password and chooses their own.
4. A right too many or too few? Change it any time; it applies at their next page.
5. Someone locked out after wrong passwords? Unlock or reset them on the same tab.
6. Someone asked for an account? **Users & rights → Requests**: check the parts, then **Approve** (or **Reject**
   with a short reason for the audit log).

## 9. Rights in one table

| Right | Opens |
|---|---|
| Admin | Admin |
| Designer | Designer (and datasets in Analytics) |
| Query | Query |
| Create views | Create view in Query |
| Edit data | Change one cell of a MongoDB document in Query |
| Ask AI | Ask AI in the bar |
| Report Server | Server |
| Analytics | Analytics |
| Python scripts | Python in Analytics |
| Pipelines (ETL) | Pipelines in Analytics |
| Run reports by URL | The report runner |

A page opened without its right shows "No access"; a page opened without signing in goes to sign-in and comes back.

## 10. Questions people ask

**Can the product change or delete my data?** Only with a right made for it. Every data source is read only, except
in Query: **Create view** (its own right; it asks first and only adds a view) and **Edit data** (its own right; it changes
one cell of a MongoDB document).

**Why do I not see Designer (or another part)?** Your account does not have that right. Ask an administrator; the
part shows after the next page you open.

**Why does a filter not change one of the visuals?** That visual's dataset is not related to the filtered column in
the **Model**. The dashboard says so on the visual. Relate the datasets in Analytics → Model.

**The hover filter is too lively for me.** Press **◎ Hover filter** in the dashboard's header to turn it off. It
stays off in this browser.

**Will others see my Filters pane?** No. It is yours and stays in this browser. To give everyone a filter, add a
slicer or a dashboard filter in **Edit**.

**A visual moves when I only wanted to select it.** Open **Format → Visual look** and tick **Lock place and size**.

**I cannot see a data source my colleague made.** Data sources belong to the person who made them. Ask an
administrator to tick **Share with everyone**, or ask your colleague to add it for you.

**My end date leaves out the last day.** It should not: the end date covers the whole day. If it does, the report's
parameter has **Include the whole end day** unticked.

**A report failed overnight.** Server → **Runs** shows the reason. Admin → **Logs** has more.

**Where is the demo data?** Only in Analytics: **Sample dashboards** on the Analytics start page installs four demo dashboards with made-up
data (marked *(demo)*). They are not shown on the Server, in Query, in the Designer or on Home, and a report
preview never makes up rows: without data a report prints its fixed text only.

**How do I get a dashboard to someone outside the product?** Download it as a `.mdash` file, or embed it on a
website (Analytics → Embed), which only works on the addresses the key allows.

## 11. Words used in this guide

| Word | Meaning |
|---|---|
| Data source (data adapter) | A saved connection to a database, a file or a sheet. Read only. |
| Query | A question to a data source: SQL, or a MongoDB pipeline. |
| Report | A fixed document made from a query: PDF, Excel or CSV. Made in the Designer. |
| Band | A horizontal strip of a report page: title, page header, detail (once per row), group header/footer, summary. |
| Parameter | A value chosen when a report runs (a date, a branch). |
| Publish | Copy a report or dashboard to a folder on the Server, so others can use it. |
| Dataset | A query's rows kept inside Analytics for fast dashboards; refreshed by hand or on a schedule. |
| Model | Which columns of different datasets match, so one visual and one filter can use several datasets. |
| Visual | One chart, table, card, map or slicer on a dashboard. |
| Slicer | A visual that is a list of values to pick; it filters the other visuals. |
| Cross-filter | Clicking a value in one visual filters the others. The hover filter does the same while you point. |
| Right | What an account may open (Designer, Query, Analytics, Server, Admin…). |
| Folder permission | Who may see, run or change the reports and dashboards in a Server folder. |
| API key | A key another system uses to run reports, limited to its folders and addresses. |
