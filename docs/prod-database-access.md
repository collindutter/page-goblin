# Reaching the Production Database (and why direct ports time out)

**Read this when:** a database client (TablePlus, psql, DBeaver, a local Django shell)
cannot reach prod Postgres, or you need shell access to the prod host and your SSH times
out.

The short answer: **prod's Hetzner Cloud Firewall allows only 80/443 from the internet,
plus 22 from the Dokploy host.** Postgres is listening fine. Do not open 5432 to the
world — tunnel to it.

---

## Step 0: The cheapest test that tells you which layer is broken (30 seconds)

Scan the same ports from **two vantage points**. This single test separates "firewall"
from "service down" from "per-IP ban", and it is the test that has resolved every
incident in this class so far.

```bash
# From your laptop
for p in 22 443 5432; do
  nc -z -G 6 -w 6 5.78.77.216 $p >/dev/null 2>&1 \
    && echo "port $p: OPEN" || echo "port $p: FAIL"
done

# From the Dokploy host (requires Tailscale — see Access chain below)
ssh root@dokploy.tail377a07.ts.net '
for p in 22 443 5432; do
  timeout 5 bash -c "cat < /dev/null > /dev/tcp/5.78.77.216/$p" 2>/dev/null \
    && echo "port $p: OPEN" || echo "port $p: FAIL"
done'
```

### Decision table

| Laptop | Dokploy host | Meaning | Next step |
|---|---|---|---|
| 22 FAIL, 443 OPEN, 5432 FAIL | 22 OPEN, 443 OPEN, 5432 FAIL | **This is the normal, healthy state.** Firewall is doing its job | Nothing is broken — use the tunnel below |
| 5432 FAIL from *both* | 5432 FAIL | Hetzner Cloud Firewall (default DROP) | Expected. Tunnel; do **not** add a 5432 rule |
| 22 FAIL from *both* | 22 FAIL | Firewall rule for 22 was dropped/changed | Hetzner Console → Firewalls → *Book Club Prod*. See `deploy-troubleshooting.md` |
| 443 FAIL too | 443 FAIL | Server down or network outage | Hetzner console / status page |
| TCP connects, then hangs with no banner | — | Service wedged, not firewall | `ss -tlnp`, container logs |

**Timeout vs. refusal is the tell.** `Operation timed out` = packets are being silently
dropped = a firewall. `Connection refused` = the packet arrived and nothing was listening
= a service problem. TablePlus's

```
connection to server at "5.78.77.216", port 5432 failed: Operation timed out
Is the server running on that host and accepting TCP/IP connections?
```

is a **timeout**, so the error's own suggestion ("is the server running?") is a red
herring. The server was running the whole time.

---

## Access chain

Prod is **not** on the tailnet. Every path to it goes through the Dokploy host.

```
your laptop --[Tailscale]--> dokploy.tail377a07.ts.net --[ssh :22]--> 5.78.77.216 (prod)
                             100.114.107.61                          book-club-prod
```

| Thing | Value |
|---|---|
| Prod host | `5.78.77.216` (`book-club-prod`) |
| Jump host | `root@dokploy.tail377a07.ts.net` — Tailscale only, owned by `collindutter@` |
| Prod SSH key | RSA key stored in Dokploy's own Postgres, `sshKeyId = dE55M11lClvmoTVXPN_DA` (shared by Prod, Dev, and Side Projects servers) |
| Postgres container | `book-club-database-bwsnxr` (`postgres:15`), published `0.0.0.0:5432` |
| Database / user | `postgres` / `postgres` |
| Password | Dokploy UI → **book-club-database** → Environment (`POSTGRES_PASSWORD`) |

Confirm Tailscale first — if the jump host is unreachable, nothing below works:

```bash
tailscale status | grep dokploy
```

---

## Getting the prod SSH key onto your laptop

**Assume you do not have this key.** It is deliberately *not* kept on any laptop — it is
the root key for Prod, Dev, and Side Projects simultaneously, so it is fetched when needed
and deleted afterwards. Every other section of this runbook depends on this one, so start
here.

The Dokploy host's *own* `~/.ssh/` does **not** contain a key that works on prod, and
neither does `/etc/dokploy/ssh/auto_generated-dokploy-local` (that one is for the Dokploy
host itself). Both fail with `Permission denied (publickey,password)`. The real key lives
in a row of Dokploy's own Postgres database, and the command below is the only way to get
it back.

```bash
PGC=$(ssh root@dokploy.tail377a07.ts.net 'docker ps --format "{{.Names}}" | grep dokploy-postgres')

ssh root@dokploy.tail377a07.ts.net \
  "docker exec $PGC psql -U dokploy -d dokploy -Atc \
   \"select \\\"privateKey\\\" from \\\"ssh-key\\\" where \\\"sshKeyId\\\"='dE55M11lClvmoTVXPN_DA';\"" \
  > ~/.ssh/dokploy_prod
chmod 600 ~/.ssh/dokploy_prod
ssh-keygen -y -f ~/.ssh/dokploy_prod   # sanity check: prints an ssh-rsa public key
```

Verified working verbatim on 2026-08-18. It shells out through Tailscale to the Dokploy
host, so `tailscale status | grep dokploy` must show the node first. `$PGC` expands
locally, which is intended — the container name carries a random Swarm suffix and changes
on every redeploy, so never hardcode it.

**Shred it when you are done:**

```bash
rm -f ~/.ssh/dokploy_prod
```

Note the table is `"ssh-key"` — hyphenated and therefore **must be double-quoted** in SQL.
`ssh_key` gives `relation "ssh_key" does not exist`.

Useful queries against that same Dokploy DB:

```sql
select name, "ipAddress", username, port, "sshKeyId" from server;
select "appName", "databaseName", "databaseUser", "externalPort" from postgres;
```

---

## Connecting TablePlus (the actual answer)

TablePlus's built-in "Over SSH" does a **single** hop, and your laptop cannot SSH to prod
directly (port 22 is scoped to the Dokploy host). So open a two-hop tunnel yourself with
`ProxyJump` and point TablePlus at localhost.

Fetch the key first if you don't have it — see *Getting the prod SSH key* above.

```bash
ssh -f -N -M -S /tmp/pgtun.sock \
  -i ~/.ssh/dokploy_prod \
  -J root@dokploy.tail377a07.ts.net \
  -L 15432:127.0.0.1:5432 \
  root@5.78.77.216
```

Verify, then connect:

```bash
nc -z -w 5 127.0.0.1 15432 && echo "tunnel OK"
```

TablePlus → new **PostgreSQL** connection, SSH tab left **off**:

| Field | Value |
|---|---|
| Host | `127.0.0.1` |
| Port | `15432` |
| User | `postgres` |
| Password | from Dokploy UI (see access map) |
| Database | `postgres` |

Tunnel management:

```bash
ssh -S /tmp/pgtun.sock -O check root@5.78.77.216    # is it alive?
ssh -S /tmp/pgtun.sock -O exit  root@5.78.77.216    # close it
```

Closing the tunnel prints `Exit request sent.` and exits **1** — that is success, not a
failure. Confirm with `nc -z -w 3 127.0.0.1 15432` returning FAIL. Then delete the key.

The `-M -S` control socket is what makes the backgrounded tunnel closable later; without
it you are hunting PIDs.

### Shell on prod

Same chain, no forward:

```bash
ssh -i ~/.ssh/dokploy_prod -J root@dokploy.tail377a07.ts.net root@5.78.77.216
```

### psql without leaving the jump host

```bash
ssh -t root@dokploy.tail377a07.ts.net \
  "ssh -i /path/to/key root@5.78.77.216 \
   'docker exec -it \$(docker ps --format \"{{.Names}}\" | grep book-club-database) psql -U postgres'"
```

---

## Do not "fix" this by opening 5432

Verified on prod: `ufw` is **inactive** and `iptables -S INPUT` is `-P INPUT ACCEPT`.
There is no host firewall. The Hetzner Cloud Firewall is the *only* thing standing between
the internet and:

- `0.0.0.0:5432` — Postgres, the whole application database
- `0.0.0.0:6379` — Redis, **no password**

Adding an "allow 5432" rule exposes the production database to the internet permanently
so that one desktop app can skip a tunnel. If you genuinely need a persistent path,
the right fixes in order of preference:

1. Put prod on the tailnet (also removes the jump-host dance entirely).
2. Ask Collin to enable Tailscale SSH on the Dokploy node — noted as an open item in
   `deploy-troubleshooting.md`.
3. Hetzner firewall rule for **22 only**, sourced to a specific IP. Home IPs rotate, so
   this needs re-doing; it is a stopgap, not a fix.

While you are in the Hetzner firewall UI for any reason, also check that Redis is not
reachable — `nc -z -w 5 5.78.77.216 6379` from a laptop must FAIL.

---

## Wrong turns (each cost real time)

| Wrong turn | Why it's wrong |
|---|---|
| Believing "Is the server running on that host?" | It's a timeout, not a refusal. The server was up and healthy. The error text lists a cause it cannot actually distinguish |
| `ssh root@5.78.77.216` from the laptop | Port 22 is firewalled to the Dokploy host. Times out identically to 5432 and looks like a *second* problem |
| `ssh root@dokploy... 'ssh root@5.78.77.216'` | The Dokploy host's root has no key for prod. `Permission denied (publickey,password)` |
| `/etc/dokploy/ssh/auto_generated-dokploy-local` | That key is for the Dokploy host itself, not managed servers. Same `Permission denied` |
| Looking for the prod key on your laptop | It is intentionally not persisted there. Re-fetch it from the Dokploy DB — that section is the prerequisite for everything else here |
| `docker ps \| grep -i postgres` on prod | Returns nothing — the container is `book-club-database-bwsnxr`. Grep the **image**, or use `ss -tlnp \| grep 5432` |
| `select ... from ssh_key` | Table is `"ssh-key"`, hyphenated, needs double quotes |
| Adding a Hetzner rule for 5432 | Exposes the prod DB (and, by the same reasoning next time, passwordless Redis) to the internet |

---

## Incident log

### 2026-08-18 — TablePlus cannot reach prod Postgres

**Symptom:** `connection to server at "5.78.77.216", port 5432 failed: Operation timed out`.

**Cause:** working as designed. Hetzner Cloud Firewall permits 80/443 from anywhere and 22
from the Dokploy host only; 5432 was never open and should not be. Verified on the host
that `book-club-database-bwsnxr` (`postgres:15`) was listening on `0.0.0.0:5432` via
docker-proxy the entire time, with no host firewall in play.

**Resolution:** two-hop `ProxyJump` tunnel to `127.0.0.1:15432`, no firewall change.

**Related:** the 2026-08-18 entry in `deploy-troubleshooting.md`. Same firewall, same
DROP-not-REJECT signature, same two-vantage-point port scan as the diagnostic. Note that
the port-22 fix from that incident was scoped to the Dokploy host — so **22 timing out
from your laptop is now the expected state**, not a regression.
