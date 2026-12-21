# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is a Book Club Management System built with Django 5.2.7 and Python 3.12+. The application supports book club creation, membership management, book selection via polls (including ranked-choice voting), meeting scheduling, and book ratings.

## Tech Stack

- **Backend**: Django 5.2.7 with async view support, Uvicorn ASGI server
- **Database**: SQLite (development), models use UUID primary keys
- **Frontend**: Tailwind CSS v4 utilities, owned layered CSS, Django Cotton components
- **Package Management**: UV (Python), mise (task runner)
- **Code Quality**: Ruff (with ALL rules enabled), Pyright, django-stubs, djlint
- **Testing**: pytest with pytest-django
- **Infrastructure**: Docker with multi-stage builds, Redis for caching

## Development Commands

All development commands use mise as the task runner:

- `mise run install` - Install Python, Node dependencies, and pre-commit hooks
- `mise run up` - Start full Docker Compose stack with watch mode
- `mise run migrate` - Run Django migrations
- `mise run makemigrations` - Create new migrations
- `mise run format` - Format code (ruff, djlint, rustywind for Tailwind classes)
- `mise run fix` - Auto-fix linting issues
- `mise run check` - Run all checks (ruff + pyright)
- `mise run test` - Run all tests
- `mise run bump:patch|minor|major` - Bump the version and commit. Pushing that commit to
  `main` releases to production; no tag push needed. See `docs/releasing.md`

## What's New Notes

Members see release notes on the What's new page (`/whats-new/`), read from
`src/core/whats_new.md`. **Only a PR with a big change members will care about adds one line
under `## Unreleased`** in that file, in a `### Group` (Meetings, Voting, Books, Clubs...): a new
feature, or a screen that works or looks clearly different. Small fixes, polish, wording tweaks,
edge cases and support for more languages get no line, and neither do CI, refactors, migration
fixes, admin-only screens or anything behind a feature flag that's still off. When unsure, leave
it out. Write it like a text to a friend: short, plain, no ticket numbers. A release lists only
its few biggest changes (about 3 to 5), so trim Unreleased to those before bumping.
`mise run bump:*` stamps Unreleased with the new version and date.

## Architecture Patterns

### Django Models and Managers

Here's a quick set of recommendations for how to implement things:

    If you need an alternate constructor for model instances, do it as a manager method (not as a classmethod on the model, or in some other class or code elsewhere). In my ORM tutorial I use the example of a model that stores an RGB color as three integer fields, and implementing a manager method that can build an instance from a hexadecimal value, like RGBColor.objects.from_hex('#000080').
    If you have a custom, complex and/or often-used query against the model’s entire table, do it as either a manager method (if you think you’ll never need to use it chained after other query methods), or as a QuerySet method (if you will need to be able to chain it after other things). And remember you can write a QuerySet subclass with your custom method(s) and then auto-generate a model manager from it.
    If you need more complex fetching of related objects from a single model instance, do it as a method on that model class.
    Any sort of logical operation on only a single model instance should be a method on the model class.
    Any sort of logical operation on a set of instances of the same model should be a method on the model’s manager or its QuerySet.

The base pattern is “things that involve one model instance go on the model class; things involving multiple or all instances go on the model’s QuerySet or manager”.


### Template Spacing

**Layout spacing is handled automatically by `base.html`**, which applies `flex flex-col gap-4` to the content wrapper. This provides consistent 16px spacing between major page sections.

**Spacing guidelines:**
- **Page-level spacing (gap-4 / 16px)**: Automatic from base.html
- **Section-level spacing (gap-3 / 12px)**: Use `<div class="flex flex-col gap-3">` to group related content
- **Tight groupings (gap-2 / 8px)**: For closely related items like form labels and inputs
- **Horizontal layouts (gap-2 to gap-3)**: Use `<div class="flex gap-X">` for inline elements

**Example:**
```html
{% block content %}
    <h1>Page Title</h1>

    <div class="flex flex-col gap-3">
        <h2>Section Title</h2>
        <p>Section content...</p>
    </div>

    <div class="flex flex-col gap-3">
        <h2>Another Section</h2>
        <div>More content...</div>
    </div>
{% endblock %}
```

**Note:** Heading margins are automatically removed within flex containers to prevent double spacing with gap utilities.

### Typography

**Use semantic heading classes instead of inline Tailwind utilities.**

| Class | Size | Weight | Use Case |
|-------|------|--------|----------|
| `.heading-page` | text-2xl/md:text-4xl | bold | Main page title (one per page) |
| `.heading-section` | text-2xl | bold | Major content divisions |
| `.heading-subsection` | text-xl | semibold | Tab headers, form sections |
| `.heading-card` | text-lg | bold | Card titles, book titles in lists |
| `.heading-item` | text-lg | semibold | Secondary item titles |
| `.heading-label` | base | semibold | Config labels, small section markers |

**Example:**
```html
{% block content %}
    <h1 class="heading-page">Page Title</h1>

    <div class="flex flex-col gap-3">
        <h2 class="heading-section">Main Section</h2>
        <p>Content...</p>
    </div>

    <div class="flex flex-col gap-3">
        <h2 class="heading-subsection">Sub Section</h2>
        <div class="pg-card">
            <h3 class="heading-card">Card Title</h3>
        </div>
    </div>
{% endblock %}
```

Use `pg-card-title` inside `pg-card-body` components.

### Client-Side Interactivity

**Datastar should only be used when traditional POST-Redirect-GET (PRG) patterns do not suffice.** When client-side interactivity is necessary, ALWAYS prefer Datastar over native JavaScript.

- **Documentation**: https://data-star.dev/docs
- **Use cases**: Dynamic UI updates, form handling, conditional rendering, AJAX requests, etc.

Always refer to the Datastar documentation when implementing interactive features in templates.

### URL Design Patterns

**Use HTTP methods instead of action verbs in URLs.** URLs should represent resources, not actions.

**Deletion pattern:**
```python
# Good - RESTful
path("resources/<id>/", resource_view, name="resource")

@require_http_methods(["GET", "DELETE"])
def resource_view(request, resource_id):
    if request.method == "DELETE":
        # Handle deletion
        pass
```

```html
<!-- Template with Datastar -->
<button
    class="pg-btn pg-btn-error"
    data-on:click="if (confirm('Delete this?')) {
        @delete('{% url 'resource' id %}', {
            headers: {'X-CSRFToken': '{{ csrf_token }}'}
        })
    }"
>Delete</button>
```

**Avoid action verbs in URLs:**
```python
# Bad - action verb in URL
path("resources/<id>/delete/", delete_resource_view)
```

**Exception:** Use POST to `/delete/` only when you need a separate confirmation page with complex user input.

**Standard URL patterns:**
- Single resource operations (GET, PATCH, DELETE): `resources/<id>/`
- Collection operations (GET list, POST create): `resources/`
- Special actions (if needed): `resources/<id>/archive/`

### UI principles

**Read `docs/ui-principles.md` before adding or changing anything people see**, and run its PR checklist. Short version: every new piece earns its space, show things only to the people they're for, show exceptions not the normal state, keep the main thing on the first phone screen, one place for each control, admin tools behind a gear, compact rows for lists, one helpful card for empty states. The Add to Home Screen tip is a deliberate exception and stays floating.

### Styling

Use owned `pg-*` components for controls and Tailwind utilities for layout. Do not add a UI framework.

- Tokens and themes: `src/css/tokens.css`
- Base styles: `src/css/base.css`
- Components: `src/css/components/`, imported by `src/css/input.css`
- Reusable markup: `src/core/templates/cotton/`
- Architecture and conventions: `docs/frontend.md`

Keep component CSS in `@layer components` so utilities can override it. Prefer native HTML controls, dialogs and disclosures; use Datastar when server-driven interaction needs it.

### Notification Badges

**Use the `<c-notification-indicator>` component for displaying count badges on containers.**

This component displays a count badge, capped at "5+", on a shared surface.

**Usage:**
```html
<c-notification-indicator :count="unranked_books_count">
    <div>
        <p class="font-medium">Title</p>
        <p class="text-sm opacity-70">Description</p>
    </div>
    <a href="..." class="pg-btn pg-btn-primary pg-btn-sm">Action</a>
</c-notification-indicator>
```

**Features:**
- Renders a styled box (`p-4 w-full rounded-lg bg-base-200`) with flexbox layout
- Badge only appears when `count` is truthy (non-zero)
- Counts above 5 display as "5+"
- Badge is positioned at top-right with `right-4` offset to prevent edge overflow

**Do NOT manually implement indicator badges** - always use this component to ensure consistent positioning and styling.

### Icons with FontAwesome

**Always use FontAwesome icons instead of inline SVGs.**

- **Documentation**: https://fontawesome.com/icons
- FontAwesome Free 6.5.1 is served from our own static files (`src/static/vendor/`), linked in `base.html`
- Use the `<i>` element with FontAwesome classes

**Sizing:** Use FontAwesome's native sizing classes instead of Tailwind width/height:
- `fa-xs` - Extra small
- `fa-sm` - Small
- `fa-lg` - Large (default for most UI icons)
- `fa-xl` - Extra large (for alerts)
- `fa-2x`, `fa-3x`, `fa-4x` - For larger decorative icons

**Example usage:**
```html
<!-- Button with icon -->
<button class="pg-btn pg-btn-primary">
    <i class="fa-solid fa-plus fa-sm"></i>
    Add Item
</button>

<!-- Alert with icon -->
<div class="pg-alert pg-alert-info">
    <i class="fa-solid fa-circle-info fa-xl shrink-0"></i>
    <span>Information message</span>
</div>

<!-- Standalone decorative icon -->
<i class="fa-solid fa-book-open fa-3x text-primary"></i>
```

**Common icons used in this project:**
- Navigation: `fa-arrow-left`, `fa-chevron-left`, `fa-chevron-right`
- Actions: `fa-plus`, `fa-gear`, `fa-ellipsis`, `fa-trash`, `fa-pen-to-square`
- Status: `fa-circle-check`, `fa-circle-xmark`, `fa-triangle-exclamation`, `fa-circle-info`
- Content: `fa-book`, `fa-book-open`, `fa-star`, `fa-trophy`, `fa-calendar`, `fa-clock`
- External: `fa-arrow-up-right-from-square`

### Static Files

- CSS entry point: `src/css/input.css`
- Generated CSS: `src/static/src/output.css`, do not edit by hand.

### Code Quality Standards

Ruff is configured with ALL rules enabled except:
- `PT` (pytest rules)
- `FIX002` (line-contains-todo)
- `COM812` (missing-trailing-comma)

All migration files (`src/**/migrations/*`) are exempt from linting.

Line length: 120 characters
Docstring style: Google convention

## Project Structure

```
src/
├── page_goblin/       # Django project config
├── core/              # Main app (models, views, templates)
├── templates/         # Project-level templates (base.html)
├── css/               # Tokens, base styles and component modules
└── static/src/        # Compiled CSS and browser scripts
```


## Running Multiple Sessions in Parallel

Several Claude Code sessions can work on different tickets at once on one machine. Each
gets its own git worktree under `.claude/worktrees/` (background jobs enter one
automatically). New worktrees branch from `origin/main`, not from local `HEAD`, so
sessions never inherit each other's in-progress work.

### Testing is already isolated - do not build anything for it

A bare worktree needs **no** `.env`, **no** `db.sqlite3`, and **no** Redis to run the
full test suite:

- `DEBUG` defaults to `True` (`settings.py:36`), so `CACHES` falls back to `LocMemCache`
  and never touches Redis.
- `DATABASE_URL` defaults to that worktree's own `src/db.sqlite3` (`settings.py:41`), and
  pytest creates its own `test_*` database anyway.

The only setup is the two traps already documented under *Project Tooling*:
`uv sync --all-groups --all-extras` (a bare `uv run pytest` builds a `.venv` without the
dev group and every test dies with a misleading settings error) and `mise trust`.

### Running the app is a singleton

Ports `8000` and `6379` are hardcoded in `docker-compose.yaml`, so **only one stack can
run at a time**, from any one worktree. To run the app in a worktree:

```bash
mise run wt:hydrate    # copies .env + db.sqlite3 from the main checkout
mise run up            # stop any other running stack first
```

The copied database is a throwaway - `DATABASE_URL` resolves to the worktree's own file,
so migrations run there never touch the main checkout's data.

### Never check out a session's branch in the main checkout

To review a session's work, run the app **in that session's worktree**. Do not
`git checkout` its branch in the main checkout.

Git refuses to check out one branch in two worktrees, so doing this forces you into a
second branch name pointing at the same commit - and that detour is how the main
checkout's working tree ends up not matching its own `HEAD`. When that happens, compose
bind-mounts `./src` straight into the container, so the app silently serves stale code
while `git status` and `git log` both look correct. This has already cost an hour of
debugging a "regression" that was actually pre-fix code being served.

**Symptom to recognise:** the page renders UI that does not exist in the current source.
Check a string you know changed (a table header, a label) directly in the working-tree
file rather than trusting the branch name.

### Hazards that are actually shared between worktrees

- **The git stash stack.** It is global. Never use bare `git stash` / `git stash pop` -
  you may pop another session's work. Prefer a temporary WIP commit.
- **Migration numbers.** Two sessions running `makemigrations` simultaneously both
  produce `0123_*` and collide on merge. Only one session should generate migrations at
  a time; the second rebases and regenerates.
- **`main` itself.** Sessions land serially - always rebase onto `origin/main` and
  fast-forward. Never force-push.

### Landing protocol

When a session's work is green (`uv run pytest src/core/tests/` passing and
`mise run check` clean), it finishes the job itself rather than leaving branches around:

```bash
git fetch origin
git rebase origin/main          # rebase, never merge
# re-run tests: a clean rebase can still break behaviour
git push origin HEAD:main       # fast-forward only; never force
gh issue close <n> --comment "..."   # see Issue Tracking for tone
git push origin --delete <branch>    # if it was pushed
```

Then remove the worktree and its branch.

**Stop and report instead of pushing** if the rebase conflicts in anything non-trivial,
if tests fail after rebasing, or if the change alters behaviour that other closed tickets
depend on. Landing is the default for green work; ambiguity is not something to resolve
by guessing.

## Documentation

Operational docs live in `docs/`:

| Doc | When to read it |
|-----|-----------------|
| `releasing.md` | **Shipping a release.** A version bump pushed to `main` tags and deploys on its own; pushing a tag by hand still works |
| `deploy-troubleshooting.md` | **A deploy failed.** Start here - triage runbook, decision table, and incident log |
| `prod-database-access.md` | **Cannot reach prod Postgres / prod SSH times out.** Access chain, SSH tunnel for TablePlus, why 5432 stays closed |
| `incidents/` | **Historical write-ups, one file per incident.** Read `incidents/README.md` for the index. History, not triage - start from a runbook above when something is broken now |
| `datastar-stale-form-state.md` | **A form field still shows or still submits a value the user already cleared.** Datastar patches the DOM instead of reloading, so file inputs keep their selection and silently re-upload on a later save. Includes the audit of every file input in the project |
| `ci.md` | **Pushing to a PR or opening many PRs.** What a push costs in Actions minutes and the habits that keep it low (push once when green, drafts skip CI, don't rebase every branch after each merge) |
| `ui-principles.md` | **Adding or changing any UI.** The rules that keep pages uncluttered, plus a PR checklist |
| `database_model.md` | Data model overview |
| `load-testing.md` | Load testing setup |
| `feature-flags.md` | **Turning an unreleased feature on or off** (e.g. `WRAPPED_ENABLED`). Which variable, where to set it in Dokploy, how to check it's live |
| `post-migration.md` / `squash-migrations.md` | Migration workflows |

Note that a green "Deploy to Production" Action does **not** mean the release reached prod -
it only proves the image built and pushed. See Step 0 of the deploy runbook.

## Project Tooling

Two pieces of tooling live in `.claude/` and are checked in. Both encode lessons that
were expensive to learn the first time, so prefer them over improvising.

| Tool | Kind | Use it when |
|------|------|-------------|
| `triage-prod` | Skill (`.claude/skills/triage-prod/`) | Prod is unreachable, a deploy looks failed, `verify-prod` is red, SSH or Postgres times out, the site returns a Cloudflare error, or the live version does not match the release tag |
| `test-red-team` | Subagent (`.claude/agents/test-red-team.md`) | Any test suite needs to be proven real - especially subagent-authored tests, and any test claiming to cover a bug fix |

### `triage-prod`

**Run `.claude/skills/triage-prod/check.sh` before forming a theory about a prod problem.**
Not after the first hypothesis - before. Three incidents were solved by that check, and
each one first burned time on a plausible-sounding cause (sshd connection exhaustion,
`MaxStartups`, disk exhaustion) that the check falsified in under a minute.

It is read-only and safe to run mid-incident. It walks DNS, TCP to the origin, the
Cloudflare edge, the origin directly, then a second vantage point on the Dokploy host,
and ends with a verdict naming the past incident that matches the signature.

The skill's `SKILL.md` carries the decision table and the ground rules. The two worth
knowing without opening it:

- **The healthy state is not "everything open".** From a laptop, 22, 5432 and 6379 are all
  supposed to be closed. SSH timing out from your machine is correct behaviour, not a
  second problem to chase.
- **Timeout means a firewall; refusal means a service.** Dokploy's `ssh2` error and
  TablePlus's "is the server running?" both conflate these and point at the wrong one.

### `test-red-team`

**Delegate to this agent instead of eyeballing a test suite** whenever tests need to be
trusted rather than merely green. It mutates the production code the tests claim to cover
- one change at a time, reverting between each - and reports which mutations survived. A
surviving mutation is a behaviour no test asserts.

This exists because 40 tests once shipped here that reimplemented production logic inside
the test module and asserted against their own copy. They passed with the bug
reintroduced. That catch should not depend on someone reading the diff carefully.

It refuses to start on a dirty tree, never commits or stashes, and never edits test files.

Two traps it documents, because they will eat a test run in a fresh worktree:

- Run `uv sync --all-groups --all-extras` first. A bare `uv run pytest` builds a `.venv`
  without the dev group, so `pytest-django` is missing and every test dies with
  `Requested setting INSTALLED_APPS, but settings are not configured` - which reads like a
  settings bug and is not one. Copying `.env` in does not fix it. `mise` also needs
  `mise trust` in a new worktree before the pre-commit hooks will run.
- Do not read pytest output with `tail`. The Sentry SDK prints logging tracebacks after
  the summary line. Grep for `passed|failed` instead.

## Notes

- ALWAYS check with me before adding a noqa to suppress a linting error
- Never manually write database migrations.
- Never bulk-write rating scale fields. A rating's `rating_scale`, `custom_scale_version` and
  `rated_by_user`, and a `CustomRatingScaleVersion`'s `words` and owner, are checked together in
  `clean()`, which `update()`, `bulk_update()` and `bulk_create()` skip. Their querysets refuse
  those fields in `update()`/`bulk_update()` and run `clean()` in `bulk_create()`; change them with
  `save()` or `BookClubRating.objects.create_or_update_rating()`. Database checks back this up where
  a database can (word counts, word numbers), but no database check can see whose words a rating uses.
