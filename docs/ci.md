# CI and Actions minutes

On Dec 20, 2026 the repo (then private) ran out of its included GitHub Actions minutes
after about 150 check runs in two days. This page says what a push costs and how to keep
that low. It matters most while the repo is private: public repos get standard runners
for free, private ones draw on the owner's monthly minutes (3,000 on Pro), and with the
spending limit at $0 every workflow stops when they run out, deploys included.

## What runs

| Workflow | When | Billed minutes (approx.) |
|----------|------|---------------------------|
| Code Quality Checks (`checks.yml`) | Every push to a PR against `main`; skipped while the PR is a draft, and for PRs that only change `docs/` or root-level `.md` files | ~4 per push |
| Auto Release + Deploy to Production | A version bump lands on `main` | ~10 per release (checks again, image build, deploy, verify) |
| Dependabot | Weekly, grouped | small |

GitHub bills each job by the minute, **rounded up**. A 15-second lint job costs a full
minute, so `checks.yml` runs two jobs (lint and tests) instead of nine. Before Dec 20 it
ran four lint jobs plus five test shards, about 17 billed minutes per push.

The test suite is fast because `src/conftest.py` swaps Django's slow password hasher for
MD5 in tests. Keep it that way: a fixture that creates users with the default hasher
costs most of a second each.

## Habits that save runs

Each push to an open PR is a full run, and a run that gets cancelled by a newer push is
still billed for the minutes it used.

1. **Run `mise run check` and `mise run test` locally before pushing**, and push once
   when green rather than pushing to see what CI says.
2. **Open work in progress as a draft PR** and mark it ready when it's done. Drafts skip
   the checks; marking ready runs them once.
3. **Don't rebase every open branch after each merge.** Rebase a branch when it actually
   conflicts, or right before it merges. A clean branch doesn't need to be on the newest
   `main` to be reviewed.
4. **Renumber migrations once, just before merging**, not on every open branch each time
   `main` moves. Only the branch that merges next needs main's latest migration number.
5. **Batch small follow-ups** (a What's new line, a copy tweak) into the PR they belong to
   instead of a separate PR.
6. **Batch releases.** Every version bump on `main` reruns the checks and builds an image.
   Several merged PRs can go out in one patch release.

## Docs-only PRs skip the checks

`checks.yml` ignores PRs whose changes are all under `docs/` or are Markdown files at the
repo root (`README.md`, `CLAUDE.md` and so on). `src/core/whats_new.md` is not at the root,
so a What's new edit still runs the checks. This relies on no branch rule requiring the
checks: a workflow skipped by a path filter never reports, so a required check would stay
pending and block the merge. If `main` ever requires these checks, replace the filter with
a small first job that detects changed paths and lets the lint and test jobs skip
themselves (a skipped job counts as passing).
