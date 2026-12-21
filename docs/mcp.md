# Connect Page Goblin to pi

```sh
pi mcp add pagegoblin --url https://pagegoblin.club/mcp
pi mcp login pagegoblin
```

Sign in with your Page Goblin account, choose a club, and review the permissions requested by pi. One authorization is for one club. In an open pi session, use `/reload` to pick up a changed configuration, then `/mcp` to see the connection. Ask “What book is my club reading?” to check the connection without changing anything.

If you used the static token setup, remove the `Authorization` header from the `pagegoblin` entry in your pi `mcp.json`. Keep only the URL. A configured header tells pi not to start OAuth.

## Permissions

`club:read` lets a client inspect the club, polls and meetings. `club:write` lets it act on your behalf, including voting, suggesting books, scheduling meetings and, for club admins, changing the club's name, bylaws and settings. Neither scope grants a club role. Page Goblin checks membership, ownership and role permissions when a tool runs. A write does not trigger another consent screen. To withdraw access, open [Connected MCP clients](https://pagegoblin.club/accounts/mcp-clients/) in Page Goblin and choose **Revoke access**. This disconnects that client from all of your clubs without affecting other members.

Mutation tools take a fresh `request_key` per intended change. Retrying with the same key and arguments returns the original result. Scheduling requires an IANA time zone and offset-aware instants.

## Deployment

Run with `DEBUG=False` and a private Django `SECRET_KEY` in production. It signs the consent request; the checked-in development key is rejected. Serve the ASGI application with lifespan support. The container entrypoint runs migrations; for a manual deploy, run `uv run python src/manage.py migrate` first. Configure:

- `MCP_PUBLIC_URL`: the public origin, not the endpoint path. In production use `https://pagegoblin.club` and include the hostname in `ALLOWED_HOSTS`. Issuer and resource metadata use this origin, not the request's Host header.
- `MCP_PUBLIC_REGISTRATION`: defaults to `True`. This allows clients to register for browser login, not to access any club without consent. Registration attempts are limited to three per minute per transport peer. Behind a reverse proxy, users share that quota unless the proxy supplies a verified peer address.
- `MCP_WRITES_ENABLED`: defaults to `False`. Set to `True` to allow mutation tools, subject to the user's grant and club permissions.
- `MCP_ALLOWED_ORIGINS`: optional explicit browser origins. Non-browser clients omit `Origin`.

Remove `MCP_BEARER_TOKEN`, `MCP_USERNAME` and `MCP_CLUB_ID` from the deployment. Clients authenticate as the person who approved access, not as a deployment-wide user.

For local development, use `http://localhost:8000` as the origin and `http://localhost:8000/mcp` as the pi URL. Run the Compose stack or `uv run granian --interface asgi --host 127.0.0.1 --port 8000 page_goblin.asgi:application` from `src/`. Django's `runserver` does not run the MCP session manager.
