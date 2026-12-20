# Deploy Troubleshooting Runbook

**Start here when a deploy fails.** This is the general triage path; incident-specific
write-ups live in [`incidents/`](incidents/README.md), indexed from the incident log at
the bottom of this page.

**Run the layered check first — it takes ~30s and does Steps 0.5 through 2 for you:**

```bash
.claude/skills/triage-prod/check.sh
```

It is read-only and safe mid-incident. It walks DNS → TCP → Cloudflare edge → origin →
the Dokploy vantage point, prints PASS/FAIL per layer, and ends with a verdict naming the
incident below that matches the signature. Read the rest of this page for the *why* and
for the fixes; the check tells you which branch you are on. (Claude Code users: this is
the `triage-prod` skill.)

---

## Step 0: Do not trust the GitHub Action

`.github/workflows/deploy-prod.yml` fires a `curl -X POST` at the Dokploy API and then
`sleep 60`. It never reads the response body and never polls deployment status.

**The Action goes green as long as the HTTP call returns — even if Dokploy immediately
fails.** A successful "Deploy to Production" run tells you the *image was built and
pushed*, and nothing whatsoever about whether it reached the server.

Always confirm what is actually live before believing a release shipped:

```bash
curl -sS https://pagegoblin.club/ht/version/; echo                 # commit and version live now
ssh root@book-club-prod 'docker service ls | grep page-goblin'   # running image tag; needs prod on your tailnet
```

An outage went unnoticed for ~2 weeks because of this. See the [2026-08-18 incident](incidents/2026-08-18-prod-port-22-firewalled.md).

---

## Step 0.5: Decide whether the deploy failed or the *check* failed

`verify-prod` failing is not proof that the release did not ship. Confirm from your own
machine before touching anything:

```bash
curl -sS https://pagegoblin.club/ht/version/; echo          # through Cloudflare
curl -sS --resolve pagegoblin.club:443:5.78.77.216 \
  https://pagegoblin.club/ht/version/; echo                 # straight at the origin
```

| What you see | What it means |
|---|---|
| Both return the expected commit | **The deploy shipped.** The CI probe is what is broken - go to the [2026-08-19 incident](incidents/2026-08-19-verify-prod-false-failure.md) |
| Origin has it, edge does not | Cloudflare is blocking or masking the request; the container is fine |
| Neither has it, both return an older commit | A real failed deploy - continue to Step 1 |
| Neither responds at all | Site outage - continue to Step 1 |

The origin cert is publicly valid, so `--resolve` needs no `-k`. If you find yourself
reaching for `-k`, Traefik is serving the wrong cert and that is its own problem.

Your laptop is not a runner. To see what *CI* sees — different egress IP, different bot
score — run the probe workflow, which deploys nothing and takes ~20s:

```bash
gh workflow run probe-prod.yml && sleep 30 && gh run view --log --workflow=probe-prod.yml
```

It hits edge and origin, with and without Tailscale, and prints status, timing, curl
stderr and the Cloudflare headers. **`cf-mitigated: challenge` means the edge blocked
CI, not that the deploy failed.**

---

## Step 1: Port scan from two vantage points (2 minutes)

**Do this before forming any theory.** It is fast, it is read-only, and it distinguishes
between every plausible cause at once. Every other diagnostic is downstream of it.

Scan the **public IP**, not `book-club-prod`. Dokploy deploys over SSH to `5.78.77.216`,
so the tailnet being healthy says nothing about whether Dokploy can get in.

```bash
# From your Mac (macOS has no `timeout`; use nc)
for p in 22 443; do
  nc -z -G 6 -w 6 5.78.77.216 $p >/dev/null 2>&1 \
    && echo "prod:$p OPEN" || echo "prod:$p FAIL"
done

# From the Dokploy host
ssh root@dokploy.tail377a07.ts.net '
for p in 22 80 443 2377; do
  timeout 5 bash -c "cat < /dev/null > /dev/tcp/5.78.77.216/$p" 2>/dev/null \
    && echo "port $p: OPEN" || echo "port $p: FAIL"
done
ping -c 3 -W 2 5.78.77.216 | tail -3
'
```

## Step 2: Read the result

| What you see | What it means | Where to go |
|---|---|---|
| 80/443 OPEN, 22 + 2377 + ICMP FAIL | **Firewall** filtering to web ports only | Hetzner Cloud Firewall, then `ufw`/`iptables` |
| 22 connects, but no SSH banner arrives | sshd is wedged — `MaxStartups` throttling, or the box is out of RAM/disk and cannot fork | `journalctl -u ssh`, `df -h`, `free -m` |
| 22 fails from one host, works from another | Per-IP ban | `fail2ban-client status sshd` |
| Everything fails including 443 | Server down or network-level outage | Hetzner console / status page |
| Everything OPEN | Not connectivity — read the Dokploy deployment log itself | Dokploy UI → Deployments |

### The error message is ambiguous — do not over-read it

Dokploy surfaces `SSH connection error: Timed out while waiting for handshake` from the
`ssh2` npm library. **`readyTimeout` covers both the TCP connect phase and the handshake
phase**, so this single string appears whether the SYN never landed or the banner never
came. It is *not* evidence that TCP connected.

Two wrong theories were chased on 2026-08-18 by assuming it meant "connected but no
banner": sshd connection exhaustion, and disk/memory exhaustion. The port scan in Step 1
falsified both in under a minute.

Same trap in the Dokploy UI: a **`client-timeout`** level in the node logs is the timeout
firing, not a diagnosis of which phase failed.

---

## Step 3: Fixes by branch

### Firewall blocking port 22

Hetzner Cloud Console → **Firewalls** → the firewall attached to *Book Club Prod* → add
inbound **TCP 22**, scoped to the Dokploy host's public IP (`46.62.201.115`) rather than
`0.0.0.0/0`. Check the project **activity log** to date the change.

Panel-level change — needs no SSH and no VNC root password.

If the Hetzner firewall is clean, it is a host firewall (`ufw status`, `iptables -L -n`),
which does require console access.

### sshd wedged

```bash
systemctl status ssh
journalctl -u ssh --since "3 hours ago" | grep -iE "maxstartups|drop|refused|error"
ss -tn '( sport = :22 )' | wc -l     # near 10+ means MaxStartups is dropping
df -h; free -m
systemctl restart ssh
```

Dokploy polls each server with 6+ probes per cycle (`docker info`, `nvidia-smi` ×3,
`docker node inspect`, `command -v nvidia-container-runtime`), **each on its own SSH
connection**. On a GPU-less CPX11 this is pure waste and can crowd sshd's default
`MaxStartups 10:30:100`. If it recurs, raise it in `/etc/ssh/sshd_config`:

```
MaxStartups 100:30:200
```

### Dokploy itself misbehaving

The Dokploy container throws `uncaughtException: Invalid state: Controller is already
closed` and can run for months without a restart, leaking state. Restart before trusting it:

```bash
docker service update --force dokploy
```

This is effectively what resolved the [February 2026 incident](incidents/2026-02-11-dokploy-0.27.0-deploy-bug.md)
(which was reached the long
way, via a failed version downgrade).

---

## Shipping without Dokploy

If the image built but Dokploy cannot deploy it, the release is *already in ghcr* and only
the trigger is broken. This needs a host shell on prod (`ssh root@book-club-prod`, which
requires prod on your tailnet; see `prod-database-access.md`):

```bash
docker service ls | grep page-goblin
docker service update --with-registry-auth \
  --image ghcr.io/collindutter/page-goblin:0.33.3 page-goblin-web-<id>
```

- **`--with-registry-auth` is required.** The ghcr package is private (an anonymous pull
  token returns `UNAUTHORIZED`); without this flag Swarm will not forward credentials to
  the node and the pull fails.
- **Pin the version tag, not `:latest`.** With `:latest` the image reference does not
  change, so Swarm may skip the re-pull and `docker service ls` cannot tell you what is
  actually running.
- **Do web first**, confirm the site is healthy, then worker and scheduler. Same reasoning
  as the 60s staggering in CI: the box is a 2 vCPU / 2GB CPX11 and "Start First" briefly
  doubles each service.

---

## Access map

| Thing | Where | Notes |
|---|---|---|
| Prod server | Dokploy remote server **Book Club Prod**, public `5.78.77.216`; tailnet name `book-club-prod` when it is on your tailnet | Dokploy serverId `5gecyObMM-N8wUx9zcBMi`. Project **Page Goblin** → **production**: Web, Worker, Scheduler, Redis, Database |
| ~~Dev server~~ | `5.78.191.224` | **Decommissioned 2026-08-19**; `deploy-dev.yml` removed in the same change (recoverable from git history if dev is rebuilt) |
| Dokploy host | `dokploy.tail377a07.ts.net` / `100.114.107.61` | public `46.62.201.115`. Control plane only; the app does not run here |

- **The Dokploy dashboard is the dependable way in.** Run management commands from the
  Web service's terminal (see *Running a management command on prod* below).
- **Direct SSH needs prod on your tailnet.** As of 2026-12-19 `book-club-prod` does not
  resolve on Ethan's tailnet, so `ssh root@book-club-prod` fails until prod is added to
  Tailscale. See *Prod dropped off the tailnet* in `prod-database-access.md`.
- **The Dokploy host is only reachable over Tailscale**, which is why `deploy-prod.yml`
  runs `tailscale/github-action` before calling the API.
- Dokploy itself manages prod over SSH to the public IP, not over Tailscale. That is why
  the Hetzner rule for 22 from `46.62.201.115` must stay.
- Hetzner VNC console asks for an OS login. These servers were provisioned with SSH keys
  and have **no root password**, so the console is a dead end. Fix access at the
  panel/firewall layer instead.

### Running a management command on prod

From the Web service's terminal in Dokploy: `cd /app && ./.venv/bin/python src/manage.py <command>`.
Details in [`prod-database-access.md`](prod-database-access.md#running-a-management-command-on-prod).

### Do not reboot prod to "fix" a deploy problem

After a reboot Traefik can come up missing, giving a Cloudflare 521. The documented fix is
Dokploy → **Setup Server**, which runs over SSH — the exact channel that is broken when
you are in this situation. You can turn a working site into a fully-down site with no way
back in.

---

## Incident log

Each incident is written up in its own file under [`incidents/`](incidents/README.md).
Newest first. Add a line here when you add a file there.

| Date | Incident | What it was |
|---|---|---|
| 2026-08-19 | [`verify-prod` red on a deploy that actually succeeded](incidents/2026-08-19-verify-prod-false-failure.md) | The *check* was broken, not the deploy. Cloudflare managed challenge (`cf-mitigated: challenge`) on CI's datacenter egress IP, swallowed by a `curl \| sed` that collapsed every failure to `unreachable` |
| 2026-08-18 | [Port 22 firewalled, deploys silently dead ~2 weeks](incidents/2026-08-18-prod-port-22-firewalled.md) | Hetzner Cloud Firewall filtered prod to 80/443. Dokploy manages over SSH, so every deploy failed while the site stayed healthy |
| 2026-02-18 | [Postgres "port is already allocated"](incidents/2026-02-18-postgres-port-already-allocated.md) | Orphaned `docker-proxy` processes holding 5432 after OOM kills; no swap configured |
| 2026-02-11 | [Dokploy 0.27.0 deployments silently no-op](incidents/2026-02-11-dokploy-0.27.0-deploy-bug.md) | Malformed SSH URL in Dokploy's own DB; UI reported success and did nothing |

---

## Follow-ups worth doing

- [ ] Make `deploy-prod.yml` fail loudly: capture the Dokploy API response, fail on
      non-2xx, and poll deployment status instead of `sleep 60`.
- [x] Add a post-deploy smoke check asserting the live version matches the tag.
      Done in `d1de60d0`, made trustworthy in `53888393` (2026-08-19 incident).
- [ ] Tailscale ACL so the CI node reaches only `dokploy`, not prod's Postgres and Redis.
- [ ] Consider alerting on "prod version != latest tag".
- [ ] Optional: exempt `/ht/version/` from the Cloudflare challenge. Only worth doing if
      the challenge is a WAF/managed rule; Bot Fight Mode cannot be scoped to a path.
      `verify-prod` no longer needs it either way.
- [ ] Reboot the Dokploy host into a current kernel (see below).

---

## Host maintenance: the Dokploy box

As of 2026-08-18 it had been up 102 days running kernel `6.8.0-111` with `6.8.0-137`
installed, plus a pending `libc6` update. Updates are being applied but never booted into.

**Rebooting this host does not take down pagegoblin.club.** Only Dokploy's own stack runs
here (`dokploy`, `dokploy-postgres`, `dokploy-redis`); the app itself runs on the separate
prod server. You lose the control panel for a few minutes, not the site.

That makes it very different from rebooting *prod*, which you should not do (see above).

Before rebooting:

```bash
# Back up the Dokploy DB first
docker exec $(docker ps -q -f name=dokploy-postgres) \
  pg_dump -U dokploy dokploy > ~/dokploy_backup_$(date +%Y%m%d).sql
```

After rebooting, verify the stack came back and that SSH to prod still works:

```bash
docker service ls --filter name=dokploy
timeout 5 bash -c "cat < /dev/null > /dev/tcp/5.78.77.216/22" && echo "prod:22 OK"
```

Do it when you are not mid-release. A stale kernel matters here beyond hygiene: this box
is internet-facing and holds the SSH keys to prod.
