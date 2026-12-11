# The checks and the releases (CI/CD)

Everything runs on GitHub Actions, from three files in `.github/workflows/`.

| Workflow | When | What it does |
|---|---|---|
| **CI** (`ci.yml`) | every pull request, every push to `main`, or by hand | Every check below |
| **Release** (`release.yml`) | a version tag (`v0.4.0`), or by hand | CI again, the regression scenarios and the speed targets; then, for a tag only, publishes |
| **Dependency check** (`dependencies.yml`) | Mondays, and when a package list changes on `main` | Known security problems in the packages |

## What CI checks

| Job | What it checks | Usual time | Stopped after |
|---|---|---|---|
| Backend (lint + tests) | a secret scan of the whole history, `ruff`, the unit tests, and the integration tests on PostgreSQL, MySQL, MongoDB and Redis | 10 min | 55 min |
| System database on SQL Server and Oracle | the service's own tables and upgrades on both | 4 min | 35 min |
| Frontend build | the pages build | under 1 min | 10 min |
| Frontend behaviour (browser tests) | people's steps in a real Chrome | 2 min | 15 min |
| Docker image | it builds, starts and answers; packages, fonts and licences are inside; the Compose file is right | 2 min | 30 min |
| Kubernetes (started on a real cluster) | the whole stack on a one-machine cluster: every part becomes ready, the web pods reach the database, and the Python runner cannot | 5 min | 30 min |

The last two start only when the first four pass. A new push to a pull request stops the checks of the push before it.

**A check that stays "in progress":** the time limits end it. To try again, **Cancel workflow** on the run's page, wait until
it says *Cancelled*, then **Re-run failed jobs**.

## Publish a release

1. In one pull request, set the new version in four places: `SERVICE_VERSION` (`backend/app/constants.py`), `version`
   (`pyproject.toml`), the version badge (`README.md`) and `newTag` (`deploy/kubernetes/kustomization.yaml`).
   `python tools/release_version.py` says whether they agree.
2. Merge it when CI is green.
3. Tag `main` and push the tag:

   ```bash
   git tag v0.4.0
   git push origin v0.4.0
   ```

4. **Actions → Release** shows the run (about 30 minutes). A tag that is not the version of the code stops at once, and a
   failed check publishes nothing.
5. When it is green there is:
   - the image `ghcr.io/mubashir-anwar/analysis:0.4.0` (and `:latest`), with a list of what is inside (SBOM) and a signed
     record of how it was built;
   - a GitHub release with notes from the merged pull requests and the deployment files.
6. **The first time only:** the package starts private. On GitHub: your profile → Packages → *analysis* → Package settings →
   **Change visibility** → Public. (Or leave it private and give servers a pull secret.)

Installing it: [DEPLOYMENT.md](../DEPLOYMENT.md#docker) and [KUBERNETES.md](KUBERNETES.md). Nothing is ever installed on a
server by itself: somebody decides when.

## What the workflows may do

- CI may only read the repository. Only the publishing job of a tag may write packages and releases, with GitHub's own
  short-lived token; there is no password or key to keep.
- New versions of the packages come once a month as pull requests (`.github/dependabot.yml`); a person merges them when CI
  is green.
