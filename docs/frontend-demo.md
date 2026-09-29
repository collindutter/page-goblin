# Reading room walkthrough

## Run

```sh
uv sync --all-groups --all-extras
npm ci
npm run build:css
uv run python scripts/browser/serve.py
```

Open http://127.0.0.1:8001. Sign in with the demo credentials in `src/demo/auth.py`.

The sandbox uses a temporary SQLite database, in-memory email and a stub job broker. It disables telemetry and the debug toolbar. It does not read or modify your application database. Stopping it discards its data.

## Walkthrough

1. **Welcome.** Open the public landing page. Follow **Sign in** to the authentication form.
2. **Your reading room.** The dashboard groups clubs, join/create actions, personal ranking and activity. Club badges mark outstanding actions.
3. **Inside a club.** Open a club. Switch between Overview, Books, Meetings and Members. Admins also see Admin. Browser Back restores the previous tab.
4. **Books and ratings.** Open a book from Books or an outstanding rating action. Choose a half-star rating and submit. Check the saved rating, then open your personal ranking.
5. **Choose together.** Open an active book poll. Review candidates, rank or select a choice, and save the vote. Closed polls show results and the selected book.
6. **Meet.** Open Meetings. Inspect a scheduled meeting or submit availability on an open proposal. Admins can create meetings and proposals.
7. **Make a club.** Use **New club** from the dashboard. Create it, inspect its empty states, and open configuration. Existing form validation and permissions apply.
8. **Your account.** Open your profile from the sidebar. Inspect ratings, notification settings and account forms. Demo mode retains its existing restrictions.
9. **Ink.** Switch **Use ink theme** in navigation. Follow another page and reload. The preference persists. Saved `dim`/`emerald` preferences migrate automatically.
10. **Pocket-sized.** At a phone width, open the navigation menu, tab through it, then press Escape. Focus returns to the menu button. Visit club tabs and forms without horizontal page scrolling.

## Automated checks

With no sandbox already using port 8001:

```sh
npx playwright install chromium webkit
export PG_DEMO_USERNAME=...  # src/demo/auth.py
export PG_DEMO_PASSWORD=...
npm run test:ui
uv run pytest src/core/tests/test_design_system.py
mise run check
```

Playwright builds CSS and starts its own isolated sandbox. It exercises Chromium desktop and WebKit mobile, including tab history, theme persistence, unavailable storage and modal navigation focus. Traces/screenshots on failure go to ignored `test-results/`.

To test an already running local sandbox, set `PG_BASE_URL`. Remote hosts are rejected. The ordinary development server may show the debug toolbar or rate-limit repeated demo logins; use the sandbox for repeatable checks.

Architecture: [frontend.md](frontend.md).
