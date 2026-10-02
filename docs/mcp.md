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

## Tools

- `get_club_context`: current book and scoped club identity.
- `inspect_polls`: polls, options, suggesters, own ballot and results.
- `inspect_meetings`: meetings, proposals, availability, selectable books and calendar links.
- `manage_poll`: directly create, edit, duplicate, nominate, edit/remove options,
  select suggesters, open, close, cancel, finalize or cast your own vote.
- `manage_meeting`: directly create/edit/delete meetings and proposals, record
  your own availability or finalize a proposal.

Each mutation is one ordinary tool call. No approval dialog, elicitation,
confirmation token or required preview step. A harness may add its own policy.

Use a fresh `request_key` for each intended change. Retrying the same key and
arguments returns the committed result without repeating the mutation. Reusing
a key with different arguments is rejected. Failed operations roll back without
reserving the key.

Scheduling requires explicit IANA zones and offset-aware instants. Ambiguous or
nonexistent proposal slots around DST are rejected. Legacy proposals with no
stored timezone use the application timezone.

## Shared domain

Pydantic commands in `core/poll_commands.py` and `core/meeting_commands.py`
define inputs. Business rules live on `BookClubPoll.objects` and
`Meeting.objects`, implemented by their manager mixins. `ManagementAction`
stores atomic execution receipts. MCP tools only bind identity and delegate.

Poll/proposal deadline transitions and reminders use the application's scheduler,
not the MCP transport. Existing push notifications run after successful commits.
