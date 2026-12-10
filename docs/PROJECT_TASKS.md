# Project board and tasks

The work on Analysis is tracked on a GitHub **Project** board with four columns: **Backlog**, **To do**,
**In progress** and **Done**. This page holds the task list to put on the board and the steps to set the board up.

## Set up the board (once, about 5 minutes)

1. On GitHub, open your profile → **Projects** → **New project** → **Board**. Name it **Analysis**.
2. In the board's **⋯ → Settings**, add the description: *Reports and dashboards in the browser: tasks, roadmap and
   testing.* Rename the columns to **Backlog**, **To do**, **In progress**, **Done** (add Backlog with **＋**).
3. Add two fields in **Settings → Custom fields**:
   - **Area** (single select): Home, Query, Designer, Analytics, Server, Admin, AI, API, Deploy, Docs, Tests.
   - **Priority** (single select): High, Medium, Low.
4. Link it to the repository: on the repository page open **Projects → Link a project → Analysis**. The board then
   shows under the repository's **Projects** tab.
5. Add the tasks below. Type each one at the bottom of a column (**＋ Add item**): the title is the **Task**, and
   opening the item lets you paste the **Description**. Later, **⋯ → Convert to issue** turns an item into an issue
   people can comment on.
6. In **Settings → Workflows**, turn on *Item closed → Done* and *Pull request merged → Done*, so finished work moves
   by itself.

## Tasks

### To do

| Task | Description | Area | Priority |
|---|---|---|---|
| Turn on private vulnerability reporting | Settings → Code security → *Private vulnerability reporting*, so the link in SECURITY.md works. | Deploy | High |
| Repository description and topics | Paste the About text and topics from the section below into the ⚙ next to **About**. | Docs | Medium |
| Publish the demonstration videos | The clips (≈36 MB) are not in git. Attach them to a GitHub Release, or put them on a video page, and link them from the README. | Docs | Medium |
| First outside test round | Share the repository with a tester; they follow TESTING.md and file a *Test report* issue. | Tests | Medium |

### Backlog (ideas)

| Task | Description | Area | Priority |
|---|---|---|---|
| Release 0.4.0 | Tag a release with notes from the merged pull requests (the version is still 0.3.0). `release.yml` runs the checks only: it builds and publishes no Docker image, so that step has to be added. | Deploy | Low |
| Watch the recovery browser test | `recovery.test.mjs` timed out once on a busy machine. All its waits already follow the page (`waitFor`, `waitForText`, at most 15 s) and it has passed in every full run since. Close this when it stays so. | Tests | Low |
| Labels for issues | Add `bug`, `enhancement`, `testing`, `docs`, `security`, `good first issue` in **Issues → Labels** (the templates already use the first three). | Docs | Low |
| Screenshots in Studio and Bold | The README shows PixelFX; add a picture of each other style. | Docs | Low |

### Waiting for a look on GitHub

These are settings of the GitHub repository, not files, so the code cannot say whether they are done: *Turn on private
vulnerability reporting*, *Repository description and topics*, *Labels for issues*.

### Done (9.0 → 9.5 and before)

| Task | Description | Pull request |
|---|---|---|
| Traffic guard, Web API data source, Analytics Format ribbon | Round 16 | #60 |
| Query helper, new Home and Admin | Round 15 | #59 |
| Request an account, Forgot password | Guards against bots | #55 – #58 |
| Sign-in tokens and load protection | Short access token + refresh token; new heavy work is refused while memory is short; stress test | #55 |
| Tool points | Safe sign-in, account requests, Setup, full screen | #52 – #54 |
| Choose a license | AGPL-3.0 plus a commercial license (`LICENSE`, `COMMERCIAL_LICENSE.md`) | #51 |
| Kubernetes | Manifests, guide, checks | #50 |
| Repository front page | README, contributing, security, templates | #49 |
| Analytics benchmarks, rate-limit matrix, zoom bar, AI audit chain | Roadmap points 2, 4, 5 and 6; data freshness; demo recorder | #48 |
| Two new looks: Studio and Bold | A Style menu per person on every page; admin default | #47 |
| Test suite split, Python isolation | Per-test time limits, unit/integration split; a separate Python runner | #46 |
| Scale | Shared tickets and files, web/worker roles, capacity planning | #45 |
| Deployment record | Admin page, fingerprints, start history | #44 |
| Password recovery | Recovery codes and a safe reset | #43 |
| API keys | Per-key limits, expiry, audit | #42 |
| Hardening | Shared rate limit, Python fail-closed, secret scan in CI, Cloudflare tunnel | #41 |
| Ask AI with rights | Tools for Analytics, Designer, Pipelines, Server; writes only after Yes | #40 |
| Rounds 1 to 8 | UI, MCP both ways, Filters pane, hover filter, layouts, bulk users, shortcuts | #31 – #39 |
| Reports and Query over several sources | Multi-source joins | #30 |

## Repository description and topics

**About** (the ⚙ next to About on the repository page):

> Browser-based reporting and analytics: design pixel-exact reports, explore dashboards across 26 kinds of data
> source, run and schedule them — with rights, an AI assistant that asks first, and a full audit trail.

**Website:** leave empty, or the address of a public demo if you run one.

**Topics:** `reporting` `analytics` `dashboards` `business-intelligence` `report-designer` `fastapi` `react`
`duckdb` `mongodb` `postgresql` `data-visualization` `self-hosted` `mcp` `python`

Tick **Releases** and **Packages** off if you do not use them, and keep **Issues** and **Projects** on.
