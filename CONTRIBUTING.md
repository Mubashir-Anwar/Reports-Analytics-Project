# Contributing to Analysis

Thank you for helping. This page says how to report a problem, propose a change and get a pull request merged.

## Report a problem or ask for something

Open an issue and pick a template:

- **Bug report:** what you did, what you expected, what happened, and the version (Admin → Overview shows it).
- **Feature request:** what you want to do and why; the part of the product it belongs to.
- **Test report:** the result of a [TESTING.md](TESTING.md) run: which steps passed and which did not.

Never paste passwords, API keys, tokens, `.env` contents or real customer data into an issue. Security problems go
through [SECURITY.md](SECURITY.md), not a public issue.

## Set up

Follow the [Quick start](README.md#quick-start) in the README. You need Python 3.11+ (CI uses 3.13), Node 22 and, for the
integration tests, the database servers in [docs/TESTING.md](docs/TESTING.md).

## Make a change

1. Branch from `main`: `feature/<short-name>`, `fix/<short-name>` or `docs/<short-name>`.
2. Keep to the rules in [ARCHITECTURE.md](ARCHITECTURE.md): one router per area, services for the logic, every route
   behind sign-in and the right it needs, data sources read-only.
3. Add or change tests with the code: a unit test in `tests/`, and a browser test in `frontend/tests/browser/` for
   anything people click.
4. A new setting goes in [docs/SETTINGS.md](docs/SETTINGS.md); a change people see goes in
   [docs/USER_GUIDE.md](docs/USER_GUIDE.md). Rebuild the PDFs with `python tools/docs_to_pdf.py` when a document changes.
5. After a frontend change, run `npm run build` in `frontend/` and commit `ui/app/` with it.

## Check before you push

```bash
ruff check .
pytest -m "not integration"
cd frontend && npm run test:browser
python tools/secret_scan.py --staged
```

CI runs the same checks, plus the integration tests, the Docker image and Kubernetes, on every pull request:
[docs/CI_CD.md](docs/CI_CD.md). When a screen changes, take its picture again (`cd frontend && node tests/browser/screenshots.mjs
../docs/screenshots <name>`); when a package changes, run `python tools/third_party_licenses.py`.

## Pull requests

- One topic per pull request, with a title that says what changes.
- Fill in the template: what and why, how it was tested, screenshots for anything visible.
- A pull request is merged when CI is green and it has been reviewed.

## The licence of your contribution

Analysis is offered under the [AGPL-3.0](LICENSE) and under a [commercial license](COMMERCIAL_LICENSE.md). By opening a
pull request you say that the work is yours to give, and that the maintainer may release it under both.

## Writing the docs

Plain words, short sentences, and say *where* and *why* as well as *what*. Name kinds of database and file freely,
but describe the product in its own words rather than comparing it to other products.
