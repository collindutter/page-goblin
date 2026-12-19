# Reaching the Production Database and Host

**Read this when:** a database client (TablePlus, psql, DBeaver, a local Django shell)
cannot reach prod Postgres, or you need a shell on the prod host.

The short answer: **the dependable way in is the Dokploy dashboard.** The app runs on
Dokploy's remote server **Book Club Prod** (project **Page Goblin** → **production**:
Web, Worker, Scheduler, Redis, Database), and each service has a terminal there. See
*Running a management command on prod* below.

Direct access (SSH, TablePlus, psql) needs prod on **your** tailnet as `book-club-prod`.
As of 2026-12-19 that name does not resolve on Ethan's tailnet, so it must be added to
Tailscale first (see *Prod dropped off the tailnet*, which ends with `tailscale up`). Prod's
Hetzner Cloud Firewall allows only 80/443 from the internet, plus 22 from the Dokploy host,
so the public IP is never the way in.

Note that `dokploy.tail377a07.ts.net` is the Dokploy control plane only. The app does not
run there.

---

## Step 0: Is Tailscale up on both ends?

```bash
tailscale status | grep book-club-prod
```

| What you see | Meaning | Next step |
|---|---|---|
| A line with `-` in the last column | Prod is online on the tailnet | Use the commands below |
| `offline, last seen ...` | Prod's tailscaled is logged out or its node key expired | See *Prod dropped off the tailnet* |
| No line at all | Your laptop is not on the tailnet, prod was never added to this tailnet, or the node was removed | Use the Dokploy route below, or add prod to Tailscale (see *Prod dropped off the tailnet*) |

---

## Access map

```
your laptop --[Tailscale]--> book-club-prod.tail377a07.ts.net (100.120.101.40)
Dokploy     --[ssh :22, public IP]--> 5.78.77.216
```

| Thing | Value |
|---|---|
| Prod host | `book-club-prod` on the tailnet, public `5.78.77.216` |
| SSH | `ssh root@book-club-prod` with your laptop key (in root's `authorized_keys`) |
| Dokploy's SSH key | RSA key in Dokploy's own Postgres, `sshKeyId = dE55M11lClvmoTVXPN_DA`. Root on Prod, Dev and Side Projects. Dokploy uses it; you should not need it |
| Postgres container | `book-club-database-bwsnxr` (`postgres:15`), published `0.0.0.0:5432` |
| Database / user | `postgres` / `postgres` |
| Password | Dokploy UI → **book-club-database** → Environment (`POSTGRES_PASSWORD`) |

---

## Running a management command on prod

Use the **Web** service's terminal in the Dokploy dashboard: project **Page Goblin** →
**production** → **Web**. Dokploy runs prod on its remote server **Book Club Prod**; the
services there are Web, Worker, Scheduler, Redis and Database. The terminal opens at `/`,
so change to the app directory first:

```bash
cd /app && ./.venv/bin/python src/manage.py <command>
```

For example, the one-off sticker backfill after the 0.38.0 release (run 2026-12-19):

```bash
cd /app && ./.venv/bin/python src/manage.py award_stickers --backfill
```

This needs no Tailscale and no SSH key, only a Dokploy login.

## Shell on prod

A container shell: the service's terminal in Dokploy, as above.

A host shell (for `docker service ...`), once prod is on your tailnet:

```bash
ssh root@book-club-prod
```

## Connecting TablePlus

TablePlus → new **PostgreSQL** connection:

| Field | Value |
|---|---|
| Host | `book-club-prod` |
| Port | `5432` |
| User | `postgres` |
| Password | from Dokploy UI (see access map) |
| Database | `postgres` |

Postgres listens on every interface, so the tailnet reaches it directly with no tunnel.
This only works once `book-club-prod` is on your tailnet (Step 0).

## psql from the host

```bash
ssh -t root@book-club-prod \
  'docker exec -it $(docker ps --format "{{.Names}}" | grep book-club-database) psql -U postgres'
```

---

## Prod dropped off the tailnet

This happened once: prod's node key expired and tailscaled logged out, leaving prod
reachable only through Dokploy. Key expiry should stay **disabled** for `book-club-prod`,
`dokploy` and `side-projects` in the Tailscale admin console.

To recover, get a shell through the Dokploy host with Dokploy's own key, then log
tailscaled back in.

```bash
KEYDIR=$(mktemp -d)
PGC=$(ssh root@dokploy 'docker ps --format "{{.Names}}" | grep dokploy-postgres')
ssh root@dokploy \
  "docker exec $PGC psql -U dokploy -d dokploy -Atc \
   \"select \\\"privateKey\\\" from \\\"ssh-key\\\" where \\\"sshKeyId\\\"='dE55M11lClvmoTVXPN_DA';\"" \
  > "$KEYDIR/key"
chmod 600 "$KEYDIR/key"

ssh -i "$KEYDIR/key" -J root@dokploy root@5.78.77.216 \
  'tailscale up --hostname=book-club-prod'   # prints a login URL; open it and approve

rm -rf "$KEYDIR"
```

`$PGC` expands locally on purpose. The container name carries a random Swarm suffix that
changes on every redeploy. The table is `"ssh-key"`, hyphenated, so it must be quoted.

The Hetzner VNC console is not a fallback. The servers have no root password.

---

## Do not open 5432 or 6379 at the Hetzner firewall

Verified on prod: `ufw` is **inactive** and `iptables -S INPUT` is `-P INPUT ACCEPT`.
There is no host firewall. The Hetzner Cloud Firewall is the only thing standing between
the internet and:

- `0.0.0.0:5432`: Postgres, the whole application database
- `0.0.0.0:6379`: Redis, **no password**

Both are reachable from every device on the tailnet, including the ephemeral node that
`deploy-prod.yml` joins. Tailscale ACLs are what limit that, not the firewall.

From a laptop, `nc -z -w 5 5.78.77.216 6379` must FAIL. The public IP should never
answer on 22, 5432 or 6379.

---

## Wrong turns

| Wrong turn | Why it's wrong |
|---|---|
| Believing "Is the server running on that host?" | Printed on a timeout, not a refusal. The server was up the whole time |
| `ssh root@5.78.77.216` from the laptop | Port 22 on the public IP is scoped to the Dokploy host and times out. Use `book-club-prod` if it is on your tailnet, otherwise the Dokploy terminal |
| `ssh root@book-club-prod` when the name does not resolve | Prod is not on your tailnet. Use the Dokploy terminal, or add prod to Tailscale first |
| Running a command on `dokploy.tail377a07.ts.net` | That host is the Dokploy control plane. The app runs on the Book Club Prod server |
| Running `manage.py` from `/` in the Dokploy terminal | The terminal starts at `/`. `cd /app` first |
| `ssh root@dokploy 'ssh root@5.78.77.216'` | The Dokploy host's root has no key for prod. `Permission denied (publickey,password)` |
| `/etc/dokploy/ssh/auto_generated-dokploy-local` | That key is for the Dokploy host itself, not managed servers |
| `docker ps \| grep -i postgres` on prod | Returns nothing. The container is `book-club-database-bwsnxr`. Grep the **image**, or use `ss -tlnp \| grep 5432` |
| `select ... from ssh_key` | Table is `"ssh-key"`, hyphenated, needs double quotes |
| Adding a Hetzner rule for 5432 | Exposes the prod DB, and by the same reasoning next time passwordless Redis, to the internet |

---

## Incident log

Each incident is written up in its own file under [`incidents/`](incidents/README.md).
Newest first. Add a line here when you add a file there.

| Date | Incident | What it was |
|---|---|---|
| 2026-08-18 | [TablePlus cannot reach prod Postgres](incidents/2026-08-18-prod-postgres-unreachable-from-tableplus.md) | 5432 was never open at the Hetzner firewall and prod had dropped off the tailnet. Resolved with a two-hop `ProxyJump` tunnel through Dokploy |
| 2026-02-18 | [Postgres "port is already allocated"](incidents/2026-02-18-postgres-port-already-allocated.md) | Orphaned `docker-proxy` processes holding 5432 after OOM kills; no swap configured |
