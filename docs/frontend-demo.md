# Page Goblin walkthrough

## Run

```sh
uv sync --all-groups --all-extras
npm ci
npm run build:css
POSTHOG_API_KEY= POSTHOG_DISABLED=True uv run python scripts/browser/serve.py
```

Open http://127.0.0.1:8001. Sign in with the demo credentials in `src/demo/auth.py`.

The sandbox establishes temporary SQLite, in-memory email, a stub job broker and disabled telemetry before loading Django settings. Run this entry point directly; wrappers that access settings first bypass isolation. Stopping it discards its temporary database.

## Walkthrough

1. **Welcome.** Open the public landing page. Follow **Sign In** to the authentication form.
2. **Dashboard.** Existing clubs, current reading and outstanding counts precede join/create. Empty accounts show join/create first. Personal ranking and activity retain their existing content.
3. **Inside a club.** Open a club. Switch between This read, Choose next, Meet, Shelf and People. Admins and managers also see Organize, with role-specific controls. Tabs stay beneath the header; browser Back restores the previous selection.
4. **Books and ratings.** Open a book from This read, Shelf or an outstanding rating action. Choose a half-star rating and submit. Check the saved rating, then open your personal ranking.
   Inspect book information beside ratings on desktop, then the stacked personal ratings rows on a phone.
5. **Choose together.** Open an active book poll. Review candidates, drag to rank (or use Up/Down on a handle), or select a choice for standard voting. Save the vote. Closed polls show results and the selected book.
6. **Meet.** Open Meet. Inspect a scheduled meeting or submit availability on an open proposal. Admins can create meetings and proposals.
7. **Make a club.** Use **Create Club** from the dashboard. Create it, inspect its empty states, and open configuration.
8. **Your account.** Open your profile from the sidebar. Inspect ratings, notification settings and account forms.
9. **Ink.** Switch **Use ink theme** in navigation. Follow another page and reload. The preference persists. Saved `dim`/`emerald` preferences migrate automatically.
10. **Pocket-sized.** Open the navigation menu on desktop and phone, tab through it, then press Escape. Focus returns to the menu button. Visit club tabs and forms without horizontal page scrolling.

## Automated checks

With no sandbox already using port 8001:

```sh
npx playwright install chromium webkit
export PG_DEMO_USERNAME=...  # src/demo/auth.py
export PG_DEMO_PASSWORD=...
POSTHOG_API_KEY= POSTHOG_DISABLED=True npm run test:ui
uv run pytest src/core/tests/test_design_system.py
mise run check
```

Playwright builds CSS and starts its own isolated sandbox. It exercises Chromium desktop and WebKit mobile, including tab history, theme persistence, unavailable storage and modal navigation focus. Traces/screenshots on failure go to ignored `test-results/`.

To test an already running local sandbox, set `PG_BASE_URL`. Remote hosts are rejected. The ordinary development server may show the debug toolbar or rate-limit repeated demo logins; use the sandbox for repeatable checks.

Draft interaction limitations and isolation lessons: [frontend-refinement.md](frontend-refinement.md).

Architecture: [frontend.md](frontend.md).
