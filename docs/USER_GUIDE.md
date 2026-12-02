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

**Why:** Home is the one place that says what *you* can do here, what to do next, and where you left off.

| On Home | What it is for |
|---|---|
| Greeting and **next step** | The first thing not done yet for your rights: add data, make a report, make a dashboard. One button takes you there. |
| **Quick actions** | One click to a new report, a new dashboard, a query, running a report, Ask AI, Team chat, and the keyboard shortcuts. You only see the ones your rights allow. |
| **How it works** (steps) | The steps for your rights, with a ✓ on those already done. |
| **Part cards** | One card per part you may open (Designer, Analytics, Query, Server): what it holds, how many data sources it has, **＋ Connect data**, and a link in. "Last used" marks the part you opened last. |
| **Recent** | Your latest reports and dashboards. |
| **How the parts fit together** | The five parts in the order the work flows, each with one line on what it does. A part without your right is greyed out. |
| **New lately** | What changed in the product recently, in one line each. |
| Admin line (admins only) | Users, failed runs in the last 24 hours, and links to Users, Logs and Admin. |

The first sign-in with a temporary password asks you to choose your own. The setup admin account works for 24 hours;
create your own administrator from the banner on Home.

## 2. The navigation bar (on every page)

- **Icons** for each part. Move the mouse onto the bar and it opens a little: each icon shows its name under it.
  Nothing on the page moves when it opens. Away from the bar, it closes again.
- On the right: **Team chat**, **Ask AI**, **Day / night**, **Theme**, and your account (password, sign out).
- **Keyboard:** `?` lists every shortcut of the page you are on; `g` then a letter goes to a part; `/` jumps to the
  search box; `Alt+Shift+D` switches day and night.

### Team chat

Talk with the people signed in at the same time. The panel opens above the page (it is never hidden behind the
bar). Shows who is online.

### Ask AI

Ask a question about your data in plain words. It answers only from what **your** rights let you read, using a model
the administrator set up on your own server. Needs the **Ask AI** right.

## 3. Data sources — where the data comes from

**Where:** in each part (Designer Setup, Analytics → Sources, Query → Sources, Server → Sources), and for everyone in
Admin → Data sources.

**Why:** the product only **reads** your data; it never changes it. Each part keeps its own data sources, so a
dashboard builder and a report designer do not get in each other's way. An administrator can share one with every
part.

What can be connected: MongoDB, PostgreSQL, MySQL, MariaDB, SQL Server, Oracle, Snowflake, ClickHouse,
Elasticsearch, Redis, SQLite, DuckDB, files (Excel, CSV, JSON, Parquet) and Google Sheets. Passwords are kept on the
server and never shown again ("URL saved").

## 4. Query — look before you build

**Where:** `/query` (right: **Query**).

**Why:** to see what is in a database and test a question before it goes into a report or a dashboard.

- Open a data source and browse its tables or collections.
- Write a query (SQL, or a MongoDB pipeline), run it, see rows or documents. It is always read-only.
- Join tables from **two different** data sources through the Analytics model.
- Save a query and reuse it in a report or a dataset.
- **Create view** (right: **Create views**): turn a query into a view in the database itself, after a confirm step.
- Several queries in tabs; closing changed tabs asks first (Save, Don't save, Close all).

## 5. Designer — make a report

**Where:** `/designer` (right: **Designer**).

**Why:** for documents that must look the same every time: invoices, statements, letters, lists, offer letters.

- **Setup:** the data source and the query, the report's parameters, and other data sources joined in.
- **Design:** the page in bands (title, page header, detail rows, group headers and footers, summary). Drop text,
  fields, images, tables, charts and barcodes on it. Layout gallery with ready layouts; your team's own layouts.
- **Preview:** the real report with real data, as PDF, Excel or CSV.
- **Publish** to a folder on the Server, so others can run it.
- Opens `.jrxml` report files; before importing it lists what will be converted and what is left out.
- The ribbon works with the keyboard: press `Alt` to see a letter on every tab and button.

## 6. Analytics — dashboards

**Where:** `/analytics` (right: **Analytics**; making datasets also needs Designer or Admin).

**Why:** to explore numbers: compare, slice, follow a trend, find what stands out.

- **Datasets:** the result of a query, kept in a fast column store so dashboards answer at once.
- **Model:** how datasets relate (customer ↔ orders), even across different databases. A filter on one dataset
  then reaches the others.
- **Dashboards:** a grid of visuals — bar, line, pie, table, card, map, slicer and more.

### Exploring a dashboard

| You do | What happens |
|---|---|
| **Click** a bar, slice or row | Every other visual shows only that value. Click again to clear it. |
| **Point** at a bar, slice or row (Hover filter on) | Every other visual follows the mouse in real time and shows only that value; move away and they come back. Turn it off with **◎ Hover filter** in the dashboard's header. |
| Use a **slicer** | Pick values; every visual follows. |
| Open **⛃ Filters** | The Filters pane: add as many filters as you need, on any column of the dashboard's datasets. Each one is a **list** of values with search, *Select all* and *Not these*; a **range** (numbers and dates: from, to); or **text** (contains, starts with, is, is not). The number on the button counts the filters in use. They are yours alone and stay in this browser. |
| **Full screen** | The dashboard fills the screen; `Esc` brings it back. |
| **Download** | One `.mdash` file, with its data or definitions only. |

### The look of a visual

In **Edit**, select a visual and open **Look** in its panel:

- **Shadow:** none, soft, medium, strong, hard (an offset block) or the theme's, in any colour.
- **Corners:** square to round (0–28 px).
- **Turn:** rotate the visual (−180° to 180°) for a playful layout.
- **Background:** the theme's, see-through, or any colour; border on or off.
- **Lock place and size:** the visual can no longer be dragged or resized by mistake.
- **Hide on phones:** leave it out on a small screen.
- **Back to the theme's look** undoes all of it.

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
- Export a folder as a ZIP.
- People without other rights can run reports by a link (right: **Run reports by URL**).

## 8. Admin — keep it all in order

**Where:** `/admin` (right: **Admin**; managing administrators needs a super admin).

| Tab | What it is for |
|---|---|
| Overview | The state of the service at a glance. |
| Users & rights | Add people (one by one, or many at once from pasted cells), give each the rights they need, lock or reset. |
| API keys | Let other systems run reports: folders, allowed addresses, expiry, rate limit. |
| Automations | Send a signed message to another tool when something happens (a report ran, failed, was published). |
| Flows | Several steps in a row: run a report, check a value, send an e-mail, call a webhook. |
| API & Postman | The whole API to try or import. |
| Data sources | Every data source of every part; share one with all parts. |
| Analytics | Storage and limits of the datasets. |
| System database | Where the product keeps its own records; backups. |
| Limits, Monitoring, Logs | Sizes and time-outs; health checks and runs; the audit trail. |
| Name & look | The product name, logo and colours. |

## 9. Rights in one table

| Right | Opens |
|---|---|
| Admin | Admin |
| Designer | Designer (and datasets in Analytics) |
| Query | Query |
| Create views | Create view in Query |
| Ask AI | Ask AI in the bar |
| Report Server | Server |
| Analytics | Analytics |
| Python scripts | Python in Analytics |
| Pipelines (ETL) | Pipelines in Analytics |
| Run reports by URL | The report runner |

A page opened without its right shows "No access"; a page opened without signing in goes to sign-in and comes back.
