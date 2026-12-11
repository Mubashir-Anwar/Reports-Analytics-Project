# Test scenarios

Every situation Analysis must handle, what has to happen, and what checks it. Each part has three kinds of scenario:
the ordinary case, the wrong input, and the misuse.

How to read the last column:

- `test_jobs` is the file `tests/test_jobs.py`, run on every change.
- `signin.test.mjs` is a browser test in `frontend/tests/browser`.
- **By hand** means a person has to look: the steps are in the scenario, or in *Testing by hand*.

How to run them is in *Running the tests*. A scenario that needs a database server counts as tested only when that
server was there: a skipped test is not a passed test.

## 1. Sign-in, accounts and rights

| No. | Scenario | What must happen | Checked by |
|---|---|---|---|
| A1 | A page is opened without signing in | The sign-in page, and after signing in the page that was asked for | `signin.test.mjs`, `test_access_rights` |
| A2 | Right name, wrong password | Refused; the same message and the same time as for a name that does not exist | `test_login_timing`, `signin.test.mjs` |
| A3 | A person types the password into the name box | Refused; what was typed is in no log, no audit event, no table | `test_no_secrets_kept` |
| A4 | Many wrong passwords in a row | The address is slowed down, then blocked; nobody else is | `test_traffic`, `test_security` |
| A5 | First sign-in with the administrator's password | An own password must be chosen; the old one stops working | `signin.test.mjs`, `test_first_setup` |
| A6 | Signing in on a second computer | The first one is signed out (or stays, when several are allowed) | `test_team` |
| A7 | Signing out, a changed password, a disabled account | Every open session ends at once, on every instance | `test_tokens`, `test_shared_security_state` |
| A8 | A stolen refresh token is used a second time | Treated as theft: the whole family of tokens is closed | `test_tokens` |
| A9 | The same one-time code or form token twice, at the same moment | Exactly one use succeeds, on every storage | `test_shared_security_state` |
| A10 | Forgot password: the e-mailed code | Works once, ends after five wrong tries, says nothing about whether the account exists | `test_password_recovery`, `recovery.test.mjs` |
| A11 | Forgot password or account request, sent by a robot | Limited per address and per account; no flood of e-mails | `test_password_recovery`, `test_account_requests` |
| A12 | A person with one right opens another part | "No access"; the API behind it refuses too | `test_regression_access`, `signin.test.mjs` |
| A13 | Every address of the service without any credentials | Refused, except the short public list | `test_regression_access`, `test_security`, `test_security_round11` |
| A14 | The Admin page for a stranger | Looks like a page that does not exist | `test_round12_security`, `test_admin_bootstrap` |
| A15 | An administrator who is no super admin makes a super admin | Refused | `test_bulk_users`, `test_people_and_access` |
| A16 | Two administrators change accounts at the same moment | Nobody's rights are lost; a name is never taken twice | `test_users_concurrency` |
| A17 | Fifty users pasted from a spreadsheet | Checked first, then made with each row's rights; the wrong rows are named | `test_bulk_users`, `round2.test.mjs` |
| A18 | The Home page | Each account sees its own parts only | `test_home` |
| A19 | Folder permissions: hidden, run, manage | The folder is missing, can be run, or can be changed; also through a team | `test_permissions`, `test_people_and_access` |

## 2. Designer

| No. | Scenario | What must happen | Checked by |
|---|---|---|---|
| B1 | A new report is drawn, saved, published | Saved privately first; on the server only after Publish | `test_workspace_and_server`, `signin.test.mjs`, `workspaces.test.mjs` |
| B2 | An incomplete report is published | Refused, and the message says what is missing | `test_workspace_and_server`, `test_designer_and_core` |
| B3 | Two people edit one report | The second save is stopped and names who saved first | `test_workspace_and_server` |
| B4 | The same report ID in two folders | Two separate reports | `test_same_id_in_folders` |
| B5 | Every element (text, picture, table, crosstab, chart, barcode …) | Prints in PDF, Excel and CSV | `test_palette_elements`, `test_dataset_components`, `test_subdatasets`, `test_element_appearance`, `test_grid_export_and_stretch` |
| B6 | Bands: title, page, group, summary, no data, background | Each prints at its place | `test_bands_and_fonts`, `test_jasper_bands`, `test_report_properties` |
| B7 | A formula that divides by zero or has a wrong type | An empty cell, never a broken report | `test_jexpr`, `test_regressions_step3`, `test_report_functions`, `test_custom_functions` |
| B8 | Urdu and other right-to-left text | Joined letters, right to left; the font is found on the machine or at `REPORT_RTL_FONT_PATH` | `test_deploy_files`, `test_bands_and_fonts` |
| B9 | The font's path has `{` or `}` in it | The path is used exactly as written | `test_deploy_files` |
| B10 | Formatted text, hyperlinks, ruler guides, layouts | Kept on save, and print as designed | `test_rich_text`, `test_hyperlinks`, `test_canvas_editing`, `test_report_layouts`, `look.test.mjs` |
| B11 | A `.jrxml`, PDF, picture or dashboard template is imported | Shows first what comes in and what is left out; Cancel changes nothing | `test_jrxml_import`, `test_design_import`, `test_powerbi`, `test_supported_imports`, `imports.test.mjs` |
| B12 | An import file with an XML attack inside | Refused | `test_security`, `test_jrxml_import` |
| B13 | Saved as `.jrxml` and read back | The same report | `test_jrxml_export` |
| B14 | A report over several data sources | Records are joined; fields leave with the source | `test_more_data_sources`, `round3.test.mjs` |
| B15 | A report without any data (a letter) | Prints once | `test_no_data_report` |
| B16 | Parameters: required, min / max, pattern, allowed values, dates | Wrong values get a plain message; dates cover the whole day | `test_parameter_rules`, `test_parameter_messages`, `test_round13_points`, `test_derived_params_and_run` |
| B17 | Read fields, and queries written in another style | The fields of the records; an unknown operator is refused, never quietly wrong | `test_read_fields`, `test_jasper_runcommand_query`, `test_fallback_and_preview` |
| B18 | A report file on the disk is broken | That one is skipped and named in the log; the rest work | `test_report_loading` |
| B19 | Preview, ruler and zoom on a small or a phone screen | Nothing is covered and Publish stays in view | `zoompill.test.mjs` |
| B20 | A `.jrxml` whose query and collection name are put together by formulas (`$P!{X}` as whole stages, lists, `c -> …`) | Imported and run; quotes, brackets or `$` typed by a reader are refused | `test_pasted_stages` |

## 3. Report Server

| No. | Scenario | What must happen | Checked by |
|---|---|---|---|
| C1 | A report is run as PDF, Excel or CSV | The file comes, and a row appears in the run log | `workspaces.test.mjs`, `test_server_resources` |
| C2 | The list of reports | Shows Last Modified By / Date and Deployed By / Date; no link to the source code | `test_deployed`, `workspaces.test.mjs` |
| C3 | A report is edited on the server | Last Modified changes, Deployed stays; the designer's copy follows | `test_deployed`, `test_server_resources` |
| C4 | Moved, copied, deleted, an older version restored | Permissions and history stay right | `test_repository_folders`, `test_storage` |
| C5 | More rows than the limit | CSV and Excel are written to disk; others say the limit | `test_capacity_and_branding` |
| C6 | A cell that begins with `=`, `+`, `-` or `@` | Written as text: it never runs as a formula | `test_report_access`, `test_regressions_step3` |
| C7 | The report fails | Status *failed* with the reason in the run log, without a password in it | `test_no_secrets_kept`, `test_query_messages` |
| C8 | A folder is exported as ZIP | Only what the person may manage | `test_export_zip` |
| C9 | The temporary folder is full or read-only | A plain message (503), nothing half-written stays | `test_more_sources` |

## 4. Schedules, automations and flows

| No. | Scenario | What must happen | Checked by |
|---|---|---|---|
| D1 | Daily, weekly, monthly, in a time zone | Runs at the right local time | `test_jobs` |
| D2 | The service was down for days | One missed run, not one per day | `test_regression_scheduler` |
| D3 | The owner lost the right, or the report is gone | A failed run and a message; nothing leaks | `test_regression_scheduler` |
| D4 | Several instances, one schedule | Runs exactly once | `test_scale` |
| D5 | Delivery to SFTP, an API, a network folder, by e-mail | The file arrives; the password is in no answer and no log | `test_schedule_delivery`, `test_no_secrets_kept` |
| D6 | A schedule with a CNIC or a PIN as parameter | Runs with the real value; it is encrypted in the database and masked on the screen | `test_no_secrets_kept` |
| D7 | The schedule is saved again with the masked value | The real value is kept | `test_no_secrets_kept` |
| D8 | An automation calls a webhook | Signed, tried again when it fails, logged; carries no parameter values | `test_automations`, `round4.test.mjs` |
| D9 | The webhook's address is looked at afterwards | Only the host and six letters are shown: the address works like a password | `test_no_secrets_kept` |
| D10 | A flow: report → check → e-mail → webhook | Stops at a condition that is not true; every step can be read | `test_flows`, `round4.test.mjs` |
| D11 | A flow that would start itself | Does not loop | `test_flows`, `test_architecture` |

## 5. Analytics

| No. | Scenario | What must happen | Checked by |
|---|---|---|---|
| E1 | A dataset is imported and refreshed | Columns found; a failed refresh keeps the old data and says so | `test_analytics`, `test_analytics_freshness` |
| E2 | Tiles, filters, slicers, hover | Numbers agree with the data; an unrelated tile says why it is not filtered | `test_analytics`, `multisource.test.mjs` |
| E3 | Datasets of several databases in one dashboard | Joined by relationships; a doubtful path is refused | `test_analytics_multi_adapter`, `test_reports_analytics_model`, `multisource.test.mjs` |
| E4 | Pipelines, Python scripts, machine learning | Work with the right; a script cannot leave its box or outlive its time | `test_analytics_pipelines`, `test_analytics_python`, `test_python_isolation`, `test_analytics_ml` |
| E5 | Many people on dashboards at once | Queries wait their turn; *busy* is said, nothing falls over | `test_analytics_load` |
| E6 | A dashboard goes full screen, to Excel, into another website | Looks the same; only the listed websites may show it | `round2.test.mjs`, `test_embed`, `test_analytics_ml` |
| E7 | Folders of dashboards | Rights of the folder count | `test_analytics_folders` |
| E8 | The theme, on every page and in an embedded dashboard | There before anything is drawn: no flash of the wrong colours | `styles.test.mjs`, `test_ui_styles` |

## 6. Query

| No. | Scenario | What must happen | Checked by |
|---|---|---|---|
| F1 | Browse, SQL, MongoDB find and aggregate | The result; mistakes are explained | `test_query_workspace`, `test_query_messages` |
| F2 | A query that writes, or reads the server's files | Refused before it reaches the database | `test_query_workspace`, `test_security`, `test_sql_dialects` |
| F3 | One cell is edited | Only with the Edit data right, and only if nobody changed it meanwhile | `test_query_edit` |
| F4 | Create view | Only with the right, only a plain read-only select | `test_query_views` |
| F5 | Changed tabs are closed | Asks: Cancel, Don't save, Save | `round2.test.mjs` |
| F6 | A text parameter holds a query operator | Stays a value: it cannot inject | `test_raw_parameters`, `test_sql_reports` |

## 7. Data sources

| No. | Scenario | What must happen | Checked by |
|---|---|---|---|
| G1 | PostgreSQL, MySQL, SQL Server, Oracle, MongoDB | Connect, read-only sessions, time limits | `test_sql_dialects`, `test_sql_reports`, `test_storage`, `test_system_db` |
| G2 | Files and sheets, SQLite, DuckDB, Redis, ClickHouse | Become tables; cannot read other files of the server | `test_more_sources`, `test_redis_server` |
| G3 | Another system's REST API | Pages are read; the key is sent over https only | `test_web_api_source` |
| G4 | An address inside the own network | Refused, unless `REPORTING_API_SOURCE_ALLOW_PRIVATE=true`; the webhook setting does not count here | `test_web_api_source` |
| G5 | The cloud's metadata address, in any spelling, or by redirect | Always refused | `test_web_api_source`, `test_security_round4` |
| G6 | The password of a data source is looked for afterwards | In no answer, log or table; encrypted in the secrets table | `test_no_secrets_kept` |
| G7 | Own, shared and server adapters | Each person sees only theirs and what was shared | `test_adapter_owners`, `test_adapter_areas`, `test_admin_sources` |
| G8 | Certificates and SSH tunnels | Checked, kept apart, removed with the source | `test_connection_options` |

## 8. API keys and embedding

| No. | Scenario | What must happen | Checked by |
|---|---|---|---|
| H1 | A key lists and runs reports | Only its folders and its scopes | `test_public_api`, `test_api_keys_owner` |
| H2 | A wrong, expired, disabled key, or a wrong network | 401 or 403, and nothing is told | `test_api_keys_owner`, `test_access_rights` |
| H3 | More calls than the key's limit | 429 with Retry-After; all instances count together | `test_api_rate_matrix`, `test_isolation_and_rate_limits`, `test_redis_server` |
| H4 | The shared counter cannot be reached | Each instance takes its share, or refuses; as set | `test_isolation_and_rate_limits` |
| H5 | Floods, wrong keys by the hundred | The address is blocked; a good key still gets through | `test_traffic` |
| H6 | The key is looked for afterwards | Only its hash is stored | `test_no_secrets_kept` |
| H7 | An embedded report on another website | Only the listed websites; fixed parameters cannot be changed | `test_embed` |

## 9. Ask AI and MCP

| No. | Scenario | What must happen | Checked by |
|---|---|---|---|
| I1 | A question about reports and numbers | Uses only what the person may see | `test_ai`, `test_ai_areas` |
| I2 | The model asks for a tool the person may not use | Refused | `test_ai` |
| I3 | The model proposes a change | Happens only after the person's yes; both are in the audit trail | `test_ai_policy` |

## 10. Is the database's data complete and clean?

| No. | Scenario | What must happen | Checked by |
|---|---|---|---|
| J1 | Passwords, keys, tokens, CNIC and PIN are used all day, then every table, log line and answer is searched | None is found | `test_no_secrets_kept` |
| J2 | A run, a request, an API call | Says who, what, when, from where, how long, how many rows, and why it failed | `test_system_db`, `test_request_log`, `test_no_secrets_kept` |
| J3 | Drafts, folders and reports | Say who made them and who changed them last | `test_no_secrets_kept`, `test_deployed` |
| J4 | Somebody changes an old audit event | The check of the chain finds it | `test_system_db` |
| J5 | The same on files, SQLite, PostgreSQL, MySQL, SQL Server, Oracle and MongoDB | The same answers | `test_system_db`, `test_regression_upgrade`, `test_admin_tools` |
| J6 | The administrator's own database | `python -m backend.app.data_check` finds no problem | `test_no_secrets_kept`, by hand |
| J7 | The secrets key is lost or changed | Nothing else stops: the value is empty and the log says why | `test_no_secrets_kept` |

What `data_check` says, and what to do:

| Line | Meaning | What to do |
|---|---|---|
| PROBLEM Secret in plain sight | A column holds something that looks like a password, a key or an unmasked number | Change that password; remove the row if it is old |
| PROBLEM secrets are stored without encryption | `REPORTING_SECRETS_KEY` is not set | Set it, then start the service again |
| PROBLEM the audit log was changed | An event was altered or removed | Compare with a backup |
| PROBLEM running or waiting for more than a day | Runs cut off by a crash | Look at the service log of that day |
| note … is empty in … rows | Rows from before the column existed, or made by the service itself | Usually nothing |
| note … point to a … row that is gone | Something was deleted; its history was kept | Nothing |

It only reads, prints no value, and may run while the service does.

## 11. Load, failure and deployment

| No. | Scenario | What must happen | Checked by |
|---|---|---|---|
| K1 | More reports at once than the server has room for | Wait, then 429 / 503 with Retry-After; pages stay fast | `test_overload`, `test_offload`, `test_capacity_and_branding`, `capacity.test.mjs` |
| K2 | A huge body, a spreadsheet bomb, deep JSON | Refused early, without filling the memory | `test_request_limits`, `test_round10` |
| K3 | A script leaves a hard or symbolic link as its result | Refused | `test_request_limits` |
| K4 | One of several instances dies | Its work is taken over once | `test_scale` |
| K5 | Upgrade from the first release, cut off half-way | Backup first, resumes, nothing lost | `test_migration_recovery`, `test_regression_upgrade` |
| K6 | Backup and restore | The same data; a damaged backup is refused | `test_migration_recovery` |
| K7 | Alerts: slow, failing, full, no database | Raised, then cleared | `test_monitoring`, `workspaces.test.mjs` |
| K8 | Docker and Kubernetes files | Safe settings; every file is there | `test_kubernetes_manifests`, `test_deploy_files`, `test_harden_env`, `test_deploy_logs_markup` |
| K9 | The deployment record | Super admins only; secrets only as *set* with a fingerprint | `test_deploy_record`, `deployrecord.test.mjs` |
| K10 | A release | One version everywhere; every package in the licence list | `test_release_and_licences` |
| K11 | Real load with many people | Run on a test machine, never on the live server | **By hand**: `tools/perf_baseline.py`, `test_perf_baseline` |

## 12. The test tools themselves

| No. | Scenario | What must happen | Checked by |
|---|---|---|---|
| L1 | Chrome is missing, or `CHROME_PATH` is wrong | The test fails at once and says what to set | `driver.test.mjs` |
| L2 | Chrome starts and says nothing, or dies in the middle | Given up after a time limit; no program is left running | `driver.test.mjs` |
| L3 | The service fails while Chrome is fine, or the other way round | The one that runs is stopped; the true cause is shown | `driver.test.mjs` |
| L4 | Windows does not allow links for this account | Only the two link tests are skipped, and they say why | `test_request_limits` |
| L5 | A required test database is missing | The run fails (`REPORTING_REQUIRE_TEST_DBS`) | `tests/conftest.py` |
| L6 | A test hangs | It is named, and the run stops | `tests/conftest.py` |

## 13. By hand, before a release

| No. | What to do | What must be seen |
|---|---|---|
| M1 | Open every page on a telephone and on a wide screen | Nothing is cut off |
| M2 | Print a long Urdu report as PDF and on paper | Joined letters, right to left |
| M3 | Send a schedule to a real mailbox | The mail arrives, and not as spam |
| M4 | Pull the network cable of the database for a minute | A plain message; everything works again by itself |
| M5 | Restore last night's backup on a test machine | The same reports and accounts |
| M6 | Use only the keyboard: Tab, Enter, Escape | Every button can be reached and seen |
