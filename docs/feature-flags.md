# Feature flags

Unreleased features can be merged and deployed while staying hidden. Each one is
behind an environment variable that is **off by default** until the feature launches;
at launch its default can flip to on in `settings.py` (as Wrapped's did). While a flag is off,
**staff and superusers still see the feature**, so it can be checked on production
before launch. Turning it on shows it to every member. No migration or code change
is needed to flip a flag.

The flags are read in `src/page_goblin/settings.py`. A feature checks its flag with
`core.services.wrapped.feature_visible(flag, user)` (or a small wrapper such as
`is_wrapped_visible(user)`), so new flags can reuse it.

| Variable | Feature | Default |
|----------|---------|---------|
| `WRAPPED_ENABLED` | PageGoblin Wrapped: the club year-in-review recap (`/book-clubs/<id>/wrapped/`) and its Overview banner, open December 1 through January 20 (`WRAPPED_CLOSES_ON` in `settings.py`). Launched Dec 20, 2026 | `True` |

## Turning a flag on in production

Only the Web service renders pages, so the Web service is the one that needs the
variable. Setting it on Worker and Scheduler too is harmless but not needed.

1. Open Dokploy, then **Page Goblin → production → Web → Environment**.
2. Add a line, for example `WRAPPED_ENABLED=True`, and save.
3. Redeploy the Web service so it picks up the new environment.
4. Check it's live (see below).

To turn it off again, set it to `False` and redeploy Web. For a flag whose default is
on (like `WRAPPED_ENABLED` since launch), removing the line turns it back on.

## Checking it's live

- From the Web service terminal in Dokploy:
  ```bash
  cd /app
  ./.venv/bin/python src/manage.py shell -c "from django.conf import settings; print(settings.WRAPPED_ENABLED)"
  ```
  It should print `True`.
- In the app, signed in as a regular member (not staff): open a club that finished a
  book this year. From December 1 through January 20 the "PageGoblin Wrapped" banner shows at
  the top of the Overview tab, and `https://pagegoblin.club/book-clubs/<club id>/wrapped/`
  opens the recap instead of a 404.

## When Wrapped closes

Each year's Wrapped closes for members after January 20 (`WRAPPED_CLOSES_ON = (1, 20)` in
`settings.py`; change that one line to move it). After that day members get a 404 on the
recap and its pictures, and the banners go away. Staff and superusers can still open any
year's recap from its link. It opens again on December 1 for the new year, so the flag can
stay on.

## Removing a flag after launch

Once a feature has been on for good, delete its variable from `settings.py`,
`.env.example`, the table above and Dokploy, and drop the check from the views and
templates in one PR.
