# MCP

PageGoblin exposes poll and meeting management through the official Python
`mcp==2.0.0` SDK. The server uses stdio, not HTTP, and has no built-in model,
subscription credentials, messaging transport or public tunnel.

## Run

Install dependencies and migrate the database you intend to manage:

```sh
uv sync --all-groups --all-extras
uv run python src/manage.py migrate
uv run python src/manage.py mcp_server --username YOUR_USERNAME --club CLUB_UUID
```

The MCP client launches this command; it is not an interactive terminal chat.
The process binds to one existing active user and club. Tools cannot choose a
different identity. Local process access is the trust boundary, so do not expose
this command through an unauthenticated remote bridge.

Reads work by default. Set `MCP_WRITES_ENABLED=True` to allow change proposals
and execution. Roles, membership and resource ownership are checked on each
operation. A superuser flag does not bypass club roles.

Example client configuration:

```json
{
  "mcpServers": {
    "pagegoblin": {
      "command": "uv",
      "args": [
        "--directory", "/absolute/path/to/page-goblin",
        "run", "python", "src/manage.py", "mcp_server",
        "--username", "YOUR_USERNAME",
        "--club", "CLUB_UUID"
      ],
      "env": {
        "MCP_WRITES_ENABLED": "True",
        "DATABASE_URL": "sqlite:////absolute/path/to/sandbox.sqlite3",
        "UV_PROJECT_ENVIRONMENT": "/absolute/path/to/page-goblin/.agent/venv"
      }
    }
  }
}
```

Use an isolated database for testing. In worktrees, check whether
`src/db.sqlite3` and `.venv` are symlinks before using their defaults.

## Tools

- `get_club_context`: current book and scoped club identity.
- `inspect_polls`: polls, options, suggesters, own ballot and results.
- `inspect_meetings`: meetings, proposals, availability, selectable books and calendar links.
- `preview_poll_change`: create, edit, duplicate, nominate, edit/remove options,
  select suggesters, open, close, cancel, finalize or cast your own vote.
- `preview_meeting_change`: create/edit/delete meetings and proposals, record
  your own availability or finalize a proposal.
- `inspect_change`: persisted preview or outcome.
- `apply_change`: request user approval through MCP elicitation, then apply the frozen change.

Use a fresh `request_key` for each intended change. Repeating the same key and
arguments returns the same preview; changed arguments require a new key.
Previews expire after 15 minutes. State or permission changes require a fresh
preview. Applied changes return a stored receipt on retries, not another mutation.

**The client must support MCP form elicitation to apply changes.** The server
shows the stored summary and requires an explicit affirmative response. Clients
without elicitation can inspect and prepare changes, but cannot apply them.
There is no tool argument that lets the model approve its own proposal.

Scheduling requires explicit IANA zones and offset-aware instants. Ambiguous or
nonexistent proposal slots around DST are rejected. Legacy proposals with no
stored timezone use the application timezone.

## Shared interface

Pydantic commands in `core/poll_commands.py` and `core/meeting_commands.py`
define inputs. Business rules live on `BookClubPoll.objects` and
`Meeting.objects`, implemented by their manager mixins. `ManagementAction`
owns frozen previews, approval state, stale-state detection and atomic outcomes.
MCP tools only bind identity, await user elicitation and call these interfaces.

Poll and proposal deadline transitions still use the application's scheduler.
Running the stdio MCP server does not start background jobs or reminders.
Existing push notifications are preserved; they run after successful commits.
