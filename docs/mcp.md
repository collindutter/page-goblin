# MCP

PageGoblin serves `/mcp` over Streamable HTTP using the official Python
`mcp==2.0.0` SDK. Local and production deployments use the same ASGI application,
authentication and tools. There is no stdio server or built-in agent.

## Server configuration

Set these environment variables in either environment:

```dotenv
MCP_BEARER_TOKEN=YOUR_RANDOM_TOKEN
MCP_USERNAME=YOUR_USERNAME
MCP_CLUB_ID=CLUB_UUID
MCP_WRITES_ENABLED=True
ALLOWED_HOSTS=localhost,127.0.0.1
```

Generate a token with `python -c 'import secrets; print(secrets.token_urlsafe(32))'`.
Store it as a secret, not in source control. Empty or short tokens deny access.
The token grants access only as the configured active club member; tools cannot
choose another identity. Roles and resource ownership are rechecked on each
call. A superuser flag does not bypass club roles.

For production, set `ALLOWED_HOSTS` to explicit public hostnames such as
`pagegoblin.club`, configure the production user/club, and use HTTPS.
Wildcard-only host configuration does not enable MCP access. Use different
tokens for local and production databases.

Non-browser MCP clients omit `Origin`. Browser origins must be explicitly listed
in `MCP_ALLOWED_ORIGINS`, for example `https://pagegoblin.club`. Cookies and query
parameters cannot authenticate MCP requests.

## Run

```sh
uv sync --all-groups --all-extras
export DATABASE_URL=sqlite:////tmp/pagegoblin-mcp-local.sqlite3
uv run python src/manage.py migrate
cd src
uv run granian --interface asgi --host 127.0.0.1 --port 8000 page_goblin.asgi:application
```

Local Compose and mise development tasks use this ASGI entry point too.
Production's Docker command uses the same application with lifespan enabled.
Do not use Django's `runserver` or Granian's `asginl` interface for MCP:
the SDK's HTTP session manager needs startup/shutdown events.

The website keeps its normal routes. MCP requires a bearer token even with
`DEBUG=True`; deployment without MCP credentials leaves the endpoint closed.
HTTP requests are stateless, so workers do not need sticky sessions.

Use an isolated database for testing. In worktrees, check whether
`src/db.sqlite3` and `.venv` are symlinks before using their defaults.

## Client configuration

Point any HTTP MCP client at the running application:

```json
{
  "mcpServers": {
    "pagegoblin": {
      "url": "http://localhost:8000/mcp",
      "headers": {
        "Authorization": "Bearer ${PAGEGOBLIN_MCP_TOKEN}"
      }
    }
  }
}
```

Set `PAGEGOBLIN_MCP_TOKEN` in the client's environment to the server's token.
Environment interpolation syntax depends on the client; Pi supports this form.

For production, change the URL to `https://pagegoblin.club/mcp` and use the
production token. No command, Python installation, local database, or model
credentials belong in the client configuration.

## Tools and scope

| Tool | Contract |
| --- | --- |
| `get_club_context()` | Scoped club/actor management capability, current book, `as_of`, and bounded recent poll/proposal summaries (up to 10 each, not exhaustive). |
| `inspect_polls(poll_id?, offset=0)` | Visible club polls, option IDs/metadata, nomination/voting eligibility, own ballot, results and settings. Draft visibility follows organizer/suggester permissions. |
| `inspect_meetings(meeting_id?, proposal_id?, offset=0)` | Club meetings/proposals, proposal slot summaries and own availability, selectable books and calendar links. Supply at most one resource ID. |
| `search_titles(command)` | Read-only Open Library title candidates with source work/edition keys, URLs, covers and pagination; never creates local books. |
| `inspect_reading_history(book_id?, offset=0)` | Current/previous/closed club books, history provenance/dates, rating eligibility/scale and own status. Explicit IDs can also resolve a book attached to this club's meetings. |
| `manage_poll(command, request_key)` | Create/update/duplicate, nominate/edit/remove options, select/randomize suggesters, open/close/cancel/finalize, extend a deadline or cast your own ballot. |
| `manage_meeting(command, request_key)` | Create/update/delete meetings/proposals, set your own availability or finalize a proposal. |
| `manage_reading(command, request_key)` | Set your own rating or current-book progress; no member identity or alternate rating scale is accepted. |

Tool discovery exposes the shared Pydantic input schemas. Commands reject unknown
or irrelevant fields. Organizer operations require current club admin/manager
permissions; ordinary members retain their own eligible nominations, votes,
availability and reading actions. All IDs are resolved in the configured club;
external catalog keys are not local book IDs. There are no approval/elicitation,
orchestration, recommendation, messaging, OAuth or administration tools.

### Pagination and catalog errors

All inspection offsets are integers from 0 to 10000. Start at zero and follow the
returned offset while it is non-null and within that bound:

- Poll lists: 10 polls, `next_offset`.
- Meeting inspection: paired pages of 20 meetings and 20 proposals using
  `next_offset`; selectable books have an independent `books_next_offset` (20).
  Proposal detail pages contain 100 slots using `next_offset`. The same supplied
  `offset` applies to the book page and the chosen list/slot page; follow each
  continuation separately if needed. Detail lookup starts at zero.
- Reading history: 20 deduplicated books, current first then most recent history,
  with `next_offset`. Explicit book lookup returns the same page envelope.
- Title search: `command={"query":"Dune","offset":0,"limit":8}`; query length
  2–200, limit 1–20, offset 0–10000. Results include `source`, `source_url`, `total`
  and `next_offset`. Search is title-only, cached for one hour by query/page.
  Timeout, network/status failures and malformed responses are retriable tool
  errors, not fabricated empty matches. Membership is checked before and after
  the external await.

Offset pages are deterministic for unchanged data, not snapshots; concurrent
club changes or upstream catalog changes can shift results. Inspection performs
no scheduler catch-up, receipt writes or notification sends.

### Own ratings and progress

`inspect_reading_history` returns `can_rate`, `can_update_progress`,
`rating_scale`, `own_status` and `ratings_visible`. When ratings are hidden,
other members' ratings, `rating_count` and `average_rating` are omitted entirely.
Other members' progress is never returned. When visible, individual ratings
include their recorded scale and the average is normalized to the club's current
scale.

Early visibility requires your own numeric rating: a progress-only record does
not unlock it. Non-ratable history remains visible with early visibility enabled;
with early visibility disabled, the existing closed-history/past-meeting rules
apply. MCP and web book detail share this policy.

`manage_reading` accepts exactly one value with `operation` and `book_id`:

```json
{"command":{"operation":"rate","book_id":"CLUB_BOOK_UUID","rating":4.5},"request_key":"my-rating-1"}
```

Ratings use the configured scale: `five_star` is 0.5–5.0 and `ten_point` is 0–10.0,
with at most one decimal place. The shared club rule permits current books,
eligible previous books, upcoming meeting books and a one-day closure buffer;
use `can_rate` rather than inferring eligibility from history alone. For progress,
use `{"operation":"progress","book_id":"CURRENT_BOOK_UUID","progress":75}`;
progress must be an integer 0–100 and is current-book only. Each operation
preserves the other own-status field. Null/deletion is not a reading operation.

### Organizer edits and schedules

Scheduling requires explicit IANA zones and offset-aware instants whose local
time and offset match that zone. Ambiguous/nonexistent proposal slots around DST
are rejected. Legacy proposals without a stored zone use the application timezone.

- Poll `create` requires title, voting type, future `poll_opens_at` (suggestion
  deadline), future `poll_closes_at` and timezone; optional `books` are complete
  title/author/URL metadata, not global book IDs (maximum five). `create_and_open`
  requires those same fields plus nonempty `books`. It validates every nomination
  and opens early atomically; failure leaves no poll/options/books or receipt.
  Existing organizer nomination exemptions are unchanged.
- Poll `update` replaces all draft settings (title/type/both deadlines/zone);
  `duplicate` requires source poll ID plus title/both new deadlines/zone.
  `add_option`/`edit_option` take complete book metadata, with an option ID for
  editing; `remove_option` takes the poll and option IDs. `select_suggesters`
  takes eligible `member_ids`; `random_suggesters` uses the club's configured
  count. Lifecycle operations take `poll_id` and remain subject to domain rules.
- `extend_deadline` takes only poll ID, strictly later future `poll_closes_at`
  and timezone. It requires persisted ACTIVE, an unexpired deadline and no
  finalized history. It cannot revive draft/expired/closed/cancelled/finalized
  polls. Votes/options and open/closed notification receipts are preserved;
  closing-soon receipts reset for the new schedule.
- `update_meeting` requires meeting ID plus one or more of book, time or location.
  Omitted fields are retained and not resubmitted to SQL UPDATE or receipt payload;
  `meeting_location:""` clears explicitly, null is rejected. A changed
  `meeting_at` requires its matching timezone; timezone alone is invalid.
  An explicit replacement `book_id` must be selectable in this club.
- Meeting creation/proposal finalization require book ID, time and zone (optional
  location), with proposal ID for finalization. Proposal create/update require
  title, selected dates, daily time range, closing instant and timezone (optional
  description), with proposal ID for update. Expired proposals cannot be edited
  back into availability collection. Availability writes take exact listed
  `slots` (maximum 32) and `availability_level` 0 or 1, updating only your entries.
  Standard ballots contain one option ID; ranked-choice ballots contain every
  option ID in rank order. No actor/member ID is accepted for either action.

For example, a location-only edit is:

```json
{"command":{"operation":"update_meeting","meeting_id":"CLUB_MEETING_UUID","meeting_location":"Library"},"request_key":"move-location-1"}
```

### Receipts and retries

Each mutation is one ordinary tool call. No approval dialog, elicitation,
confirmation token or required preview step. A harness may add its own policy.
Use a fresh nonblank `request_key` (maximum 512 characters) for each intended
change. Retrying the same key and normalized arguments returns the committed
result without repeating the mutation. Keys are scoped by actor and club across
all write tools; a different kind/payload with the same key is rejected. Failed
operations roll back without reserving the key. Write permission, active
membership and `MCP_WRITES_ENABLED` are checked before receipt replay too.

Receipts atomically cover the database change, not external notification delivery.
They are not approval tokens. Treat the returned result as the original committed
result, not a fresh resource projection; inspect again for current state.

### Effective versus persisted state

Poll/proposal projections include deadline-aware `status` and database
`persisted_status`. Scheduler lag may make them differ. Exact deadlines are
closed, not still accepting writes. A populated overdue draft poll projects
ACTIVE between opening/closing and CLOSED after closing; an empty due poll
projects CANCELLED. Expired DRAFT/OPEN proposals project CLOSED. Persisted
terminal states remain terminal. Suggestions/votes/availability recheck current
state and membership under locks, so disconnecting MCP cannot extend deadlines.

## Backend scheduling and deployment contract

Automatic closing and reminders are backend responsibilities, independent of MCP
clients, HTTP lifespan or an agent session. The existing `run_scheduler` command
uses APScheduler's `DjangoJobStore` to enqueue Dramatiq `process_polls_task`,
`process_proposals_task` and `process_reminders_task` every minute. These scans run
immediately on scheduler startup/restart, coalesce missed ticks, accept delayed
execution and allow one concurrent enqueue per job. This does not limit Dramatiq
worker concurrency. Actors invoke the shared management commands and retry errors
up to three times with 1–60-second backoff. No parallel MCP scheduler is needed.

Scans use persisted deadlines/receipts rather than an in-memory timer per resource.
After downtime, overdue populated drafts close directly without a false opening
notification, empty due polls cancel, and expired draft/open proposals close.
Repeated transitions are locked and receipt-deduplicated. Reminder scans catch up
only while an event's reminder window is still open (two hours for suggestions,
polls and proposals; one day for meetings/rating prompts). They do not send stale
reminders for events already past. Deferred sends happen after successful commits.

Observed repository configuration (not verified production runtime):

- `docker-compose.yaml` defines `web`, `scheduler`, `dramatiq-worker` and Redis.
  Scheduler and worker use the same image/env file/database and the same
  `DRAMATIQ_REDIS_URL=redis://redis:6379/1`, and restart unless stopped. Redis uses
  an AOF-backed named volume. These services must be kept running even if nobody
  is connected to MCP.
- `Dockerfile` defaults to the ASGI web server; scheduler and worker require the
  command overrides `python src/manage.py run_scheduler` and
  `python src/manage.py rundramatiq --threads 2 --processes 1` using the image venv.
  The common entrypoint migrates before launching the selected process.
- `.github/workflows/deploy-prod.yml` requests separate Dokploy web, worker and
  scheduler deployments using `DOKPLOY_APP_ID`, `DOKPLOY_WORKER_APP_ID` and
  `DOKPLOY_SCHEDULER_APP_ID`. Operators must configure those applications with
  the same release/database/broker and the correct commands, persistent Redis,
  migrations and a single scheduler process. Repository configuration does not
  prove those settings or worker/scheduler health. `verify-prod` verifies only
  the web version; it does not verify background execution. Do not infer scheduler
  health from a green web deployment.

The job store, Redis queue and domain receipts support recurring catch-up, but do
not guarantee exactly-once notification delivery. A crash after commit before an
`on_commit` send can lose delivery; a saved receipt does not replay that send.
Some older reminder kinds still send before recording their receipt and can
repeat after interruption. No transactional outbox was added. Monitor scheduler
logs, worker failures/queue lag and persisted resource state separately.

### Local manual processing

Use a deliberately isolated database, migrate it first, and optionally run dry
scans before applying changes (never default to a shared worktree database):

```sh
export DATABASE_URL=sqlite:////tmp/pagegoblin-mcp-local.sqlite3
uv run python src/manage.py migrate
uv run python src/manage.py process_polls --dry-run
uv run python src/manage.py process_proposals --dry-run
uv run python src/manage.py process_reminders --dry-run
uv run python src/manage.py process_polls
uv run python src/manage.py process_proposals
uv run python src/manage.py process_reminders
```

These commands invoke real backend rules without MCP or Redis; non-dry runs
commit transitions/receipts and may send configured external notifications. To
run the existing periodic path locally, use a dedicated Redis broker and run
`mise run worker` and `mise run scheduler` in separate terminals with the same
explicit database/broker environment. Do not start a second shared Compose stack
or scheduler against an already-running deployment.

## Shared domain and validation

Pydantic commands in `core/poll_commands.py`, `core/meeting_commands.py` and
`core/reading_commands.py` define inputs. Business rules live on
`BookClubPoll.objects`, `Meeting.objects`, `BookClubRating.objects` and models,
implemented by manager mixins. `ManagementAction` stores atomic execution
receipts. Thin async MCP adapters bind identity and delegate via
`thread_sensitive=True` sync-to-async calls; the catalog HTTP await is external.

Run checks/tests without accessing the worktree's default database:

```sh
uv sync --all-groups --all-extras
mise trust
DATABASE_URL=sqlite:////tmp/pagegoblin-launch-tests.sqlite3 mise run check
DATABASE_URL=sqlite:////tmp/pagegoblin-launch-tests.sqlite3 uv run pytest src/core/tests/
```

Tests use real ORM and official MCP `Client.call_tool`, mocking external services
only. Automated checks do not establish live production state; independent review,
mutation testing and deployment/HTTP smoke are separate acceptance gates.
