# Releasing

A release is a version bump on `main`. Pushing the bump commit is the whole release: no
tag push is needed.

```bash
mise run bump:patch   # or bump:minor / bump:major
git push origin main
```

`mise run bump:*` bumps the version in `pyproject.toml` and `uv.lock`, turns the
`## Unreleased` section of `src/core/whats_new.md` into `## X.Y.Z (date)` (the notes members
see on the What's new page), commits `chore: bump version to X.Y.Z`, and makes a local
`vX.Y.Z` tag. You do not have to push that tag.

Before bumping, trim Unreleased in `src/core/whats_new.md` to the few biggest changes members
will notice in this release, about 3 to 5 lines. Drop small fixes and polish, even when a PR
added a line for them.

## What happens on GitHub

When a push to `main` changes the version in `pyproject.toml`, the **Auto Release**
workflow (`.github/workflows/auto-release.yml`):

1. Compares the version before and after the push. No change means no release.
2. Creates the tag `vX.Y.Z` on the pushed commit, unless that tag already exists.
3. Calls **Create Release** (GitHub Release with generated notes) and **Deploy to
   Production** (checks, image build, Dokploy deploy, `verify-prod`) for that tag.

The deploy runs inside the Auto Release run, not on the tag. A tag created with
`GITHUB_TOKEN` does not start other workflows, so relying on the tag event would never
deploy.

Check the result at https://pagegoblin.club/ht/version/, and see Step 0 of
[deploy-troubleshooting.md](deploy-troubleshooting.md) before believing a green run.

## Pushing the tag yourself still works

`git push origin vX.Y.Z` runs Deploy to Production and Create Release on the tag, as
before. The tag is the lock, so the same version never deploys twice:

- If the tag reaches GitHub first, Auto Release sees it and skips.
- If Auto Release creates it first, your later push of the same tag is either a no-op
  (same commit) or rejected (already exists), so no second deploy starts.

All production deploys share one concurrency group (`production-deploy`), so two
different releases queue instead of overlapping, and a running deploy is never
cancelled. The checks a release runs before deploying are never cancelled either: two
version bumps that land close together run their checks one after the other.

## Setup

No secrets beyond the ones Deploy to Production already uses. Auto Release asks for
`contents: write` (create the tag and the GitHub Release) and `packages: write` (push the
image) in the workflow file itself.

## Things to know

- Only the version in `pyproject.toml` triggers a release. Merging a branch that does not
  change it never deploys.
- A failed checks job after the tag is created leaves the tag in place with nothing
  deployed, same as a manual tag push whose checks fail. Fix forward with a new bump.
- To redeploy an existing version, run Deploy to Production by hand (workflow_dispatch)
  or push the tag if it is not on GitHub yet.
