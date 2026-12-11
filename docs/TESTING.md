# Running the tests

The backend has about 1,400 tests in `tests/`, in two groups:

| Group | What it needs | How long (a laptop) | Run it with |
|---|---|---|---|
| **unit** | Python only, no database server | ~10 min | `pytest -m "not integration"` |
| **integration** | the database servers below | ~5 min | `pytest -m integration` |

Every situation the tests cover, with the file that covers it, is listed in [TEST_SCENARIOS.md](TEST_SCENARIOS.md).

There are also browser tests in `frontend/tests/browser` (Chrome; see the end of this page).

A test belongs to the **integration** group when its file talks to a real database server through a `*_TEST_URL`.
The list is `INTEGRATION_MODULES` in `tests/conftest.py`. Run without those URLs, the integration tests skip their
server cases and still run the rest.

## 1. Set up once

- **Python 3.13.** CI tests with 3.13; 3.11 and 3.12 work too.
- **A virtual environment** with the exact versions the image ships:

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt -c constraints.txt
```

The tests never read the project's `.env`, and they never use the real data folder. `tests/conftest.py` gives each
run a throwaway data folder and removes storage settings inherited from the shell.

## 2. Unit tests (no services)

```bash
pytest -m "not integration"
```

## 3. Integration tests (database servers)

Start the servers you want to test and point a URL at each one. Use test servers only: the tests create and drop
schemas and collections.

| Server | Setting | Example (the same as CI) |
|---|---|---|
| PostgreSQL 16 | `PG_TEST_URL` | `postgresql://reporting_test:reporting_test@127.0.0.1:5432/reporting_test` |
| MySQL 8.4 | `MYSQL_TEST_URL` | `mysql://reporting_test:reporting_test@127.0.0.1:3306/reporting_test` |
| MongoDB 8 | `MONGO_TEST_URL` | `mongodb://127.0.0.1:27017` |
| Redis 7 | `REDIS_TEST_URL` | `redis://127.0.0.1:6379/0` |
| SQL Server 2022 | `MSSQL_TEST_URL` | `sqlserver://sa:<password>@127.0.0.1:1433/master` |
| Oracle 23 Free | `ORACLE_TEST_URL` | `oracle://reporting_test:reporting_test@127.0.0.1:1521/?service_name=FREEPDB1` |

The quickest way to get them is Docker, using the same images as `.github/workflows/ci.yml`:

```bash
docker run -d --name t-pg    -p 5432:5432  -e POSTGRES_USER=reporting_test -e POSTGRES_PASSWORD=reporting_test -e POSTGRES_DB=reporting_test postgres:16
docker run -d --name t-mysql -p 3306:3306  -e MYSQL_ROOT_PASSWORD=root -e MYSQL_DATABASE=reporting_test -e MYSQL_USER=reporting_test -e MYSQL_PASSWORD=reporting_test mysql:8.4
docker run -d --name t-mongo -p 27017:27017 mongo:8.0
docker run -d --name t-redis -p 6379:6379   redis:7-alpine
```

Then run:

```bash
export PG_TEST_URL=... MYSQL_TEST_URL=... MONGO_TEST_URL=mongodb://127.0.0.1:27017 REDIS_TEST_URL=redis://127.0.0.1:6379/0
REPORTING_REQUIRE_TEST_DBS=PG,MYSQL,MONGO,REDIS pytest -m integration
```

## 4. Settings that make a run trustworthy

| Setting | Default | What it does |
|---|---|---|
| `REPORTING_TEST_TIMEOUT` | `300` | The most seconds one test may take. A test that runs longer is named, the stack of every thread is printed, and the run stops with exit code 3: you see *where* it hung instead of waiting for CI to give up. `0` turns the limit off (for a debugger). |
| `REPORTING_REQUIRE_TEST_DBS` | empty | A comma-separated list such as `PG,MYSQL,MONGO` (names as in `<NAME>_TEST_URL`). A test that would skip because one of those URLs is missing **fails** instead. CI sets it, so a database that did not start cannot pass quietly as "skipped". |

## 5. The way CI runs them

`tools/ci_pytest.py <name> [pytest arguments]` runs one group and leaves a record:

- `test-reports/<name>.log`: the whole output;
- `test-reports/<name>.xml`: a JUnit report;
- the 25 slowest tests;
- on GitHub: an annotation for every failure, and a step summary with the result, the time taken and the slowest tests.

The `test-reports` folder is kept as a CI artifact.

| CI job | Steps |
|---|---|
| Backend (lint + tests) | lint, then **unit** (25 min limit), then **integration** on PostgreSQL, MySQL and MongoDB (20 min limit, all three required) |
| System database on SQL Server and Oracle | the system database tests and upgrade rehearsals on both (both required) |
| Frontend behaviour (browser tests) | builds the pages and drives them in Chrome |

You can run the same thing locally:

```bash
python tools/ci_pytest.py unit -m "not integration"
```

The backend counts as passing only when every group has finished, with no hung test and no required database
skipped.

## 6. Browser tests

```bash
cd frontend
npm ci
npm run build
REPORTING_SKIP_ENV_FILE=1 npm run test:browser
```

They start their own service on throwaway storage and use the Chrome already installed on the machine. When Chrome
is somewhere unusual, or is not found, set `CHROME_PATH` to the program itself:

```bash
CHROME_PATH=/usr/bin/chromium npm run test:browser
```

The tests need a temporary folder they may write to (`TEMP` and `TMP` on Windows, `TMPDIR` elsewhere): it holds the
throwaway data and Chrome's profile. When Chrome or the service cannot start, the test fails at once with the reason
and stops the other one, so a run never hangs. A new browser test starts and stops both with `startAll()` and
`stopAll()` of `harness.mjs`.

If a test
fails, its screenshot is saved in `frontend/tests/browser/output/`.

A test that only fails when the whole suite runs on a busy machine is a timing problem in the page or in the test,
not bad luck: run it alone (`node --test tests/browser/<file>.test.mjs`), then fix the wait it depends on.
