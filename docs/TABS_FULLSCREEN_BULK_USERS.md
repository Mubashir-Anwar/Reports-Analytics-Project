# Query tabs, full-screen dashboards, many users at once

## Query: closing tabs

* A tab with changes not saved shows a small square after its name. A change is new SQL text, aggregation stages,
  a find filter / sort / projection, or the builder's tables, joins, columns and filters. Moving builder tables or
  changing the row limit is not a change. Saving the tab (💾) makes it clean again.
* Closing such a tab asks **Save / Don't save / Cancel**. Enter saves, Esc cancels.
  * **Save:** a tab opened from one of *my* saved queries is saved into it straight away. Any other tab asks for a
    name first, one tab at a time ("Save “SQL 1” before closing").
  * **Don't save:** the tab closes and its changes are lost.
* **⊠ Close all** sits at the right end of the tab bar when two or more tabs are open (keyboard: Alt + Shift + W).
  It asks once for every changed tab and closes the unchanged ones with them.
* Right-click a tab for: Close, Close others, Close tabs to the right, Close the unchanged tabs, Close all.
* Alt + W closes the current tab, and a middle click closes any tab. The browser keeps Ctrl + W for itself.
* Code: `frontend/src/query/tabState.js` (what "changed" means and what Save keeps) and
  `frontend/src/query/CloseTabs.jsx` (the question).

## Dashboards: full screen (Analytics and the Analytics Server)

* Open full screen with **⛶ Full screen** on the dashboard, with Analytics → Home → Full screen, from the File menu,
  or with the **F** key.
* It uses the browser's own full screen. When the browser does not allow it (for example inside another page), the
  dashboard fills the window instead.
* **Fit to screen** (the default) makes the rows taller or shorter so the whole dashboard fits the screen. **Scroll**
  keeps the normal sizes.
* The bar on top shows the name, when the data was read, auto refresh, Fit / Scroll, Reload (Ctrl + Enter) and Exit.
  It hides while the mouse rests.
* Esc or F leaves full screen. Starting to edit also leaves it.
* Filters, slicers and clicks on charts work as usual. On the Server, the folder permissions still apply.

## Admin → Users → Add many

* A table with one row per account: username, full name, e-mail, phone, first password, rights (each row its own),
  and Super admin (only a super admin sees that column).
* Ways to fill it:
  * type the rows;
  * paste cells from a spreadsheet into a username box (one account per line);
  * **Read a CSV…**, with a header in any order, or without one in this order: username, full name, e-mail, phone,
    rights, password.
* In the file, rights are ids or labels separated by `;` (for example `designer; query; Report Server`). A word that is
  not a right is shown in red and nothing is guessed.
* **⤓ CSV template** gives the columns.
* **"Rights for new rows"** sets the ticks for rows added later. **Use for every row** gives those rights to every row.
* **✓ Check** asks the server about every row without creating anything: name taken, name or e-mail twice in the list,
  e-mail, rights the caller may not give, password length.
* **Create** makes the good rows. Rows with a problem stay in the table with the reason.
* A row without a password gets a strong generated one (14 letters and digits, no look-alikes). It is shown only once,
  to **Save as CSV** or **Copy**. Everyone chooses their own password at the first sign-in.
* The same rules apply as for one account: only a super admin may create administrators, and every account is in the
  audit log (plus one `user.bulkCreated` entry).

API (Admin right): `POST /api/admin/users/bulk` with the body below. At most 200 accounts per request.

```json
{ "users": [ { "username": "ali.khan", "fullName": "Ali Khan", "email": "ali@company.com",
               "rights": ["designer", "query"], "superAdmin": false, "password": "" } ],
  "dryRun": true, "requireEmail": true }
```

It answers with one result per row:

```json
{ "results": [ { "row": 1, "username": "ali.khan", "status": "ok | created | error", "field": "", "message": "",
                 "password": "only when generated" } ],
  "created": 0, "failed": 0, "dryRun": true }
```
