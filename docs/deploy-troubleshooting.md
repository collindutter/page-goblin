# Deploy Troubleshooting Runbook

**Start here when a deploy fails.** This is the general triage path; incident-specific
logs live in the sibling docs (e.g. `dokploy-0.27.0-troubleshooting.md`).

---

## Step 0: Do not trust the GitHub Action

`.github/workflows/deploy-prod.yml` fires a `curl -X POST` at the Dokploy API and then
`sleep 60`. It never reads the response body and never polls deployment status.

**The Action goes green as long as the HTTP call returns — even if Dokploy immediately
fails.** A successful "Deploy to Production" run tells you the *image was built and
pushed*, and nothing whatsoever about whether it reached the server.

Always confirm what is actually live before believing a release shipped:

```bash
# From the prod server
docker service ls | grep page-goblin        # shows the running image tag
```

An outage went unnoticed for ~2 weeks because of this. See the 2026-08-18 incident below.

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
| Both return the expected commit | **The deploy shipped.** The CI probe is what is broken - go to the 2026-08-19 incident |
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

This is effectively what resolved the February 2026 incident (which was reached the long
way, via a failed version downgrade).

---

## Shipping without Dokploy

If the image built but Dokploy cannot deploy it, the release is *already in ghcr* and only
the trigger is broken. From the prod server:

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
| Prod server | `5.78.77.216` | Dokploy serverId `5gecyObMM-N8wUx9zcBMi` |
| ~~Dev server~~ | `5.78.191.224` | **Decommissioned 2026-08-19**; `deploy-dev.yml` removed in the same change (recoverable from git history if dev is rebuilt) |
| Dokploy host | `dokploy.tail377a07.ts.net` / `100.114.107.61` | public `46.62.201.115` |

- **The Dokploy host is only reachable over Tailscale** — that is why `deploy-prod.yml`
  runs `tailscale/github-action` before calling the API. `tailscale status` to confirm
  you are connected.
- The node is owned by `collindutter@`. **Tailscale SSH is disabled**, so it needs a real
  key. Enabling Tailscale SSH on it would remove this whole class of access problem.
- Hetzner VNC console asks for an OS login. These servers were provisioned with SSH keys
  and likely have **no root password at all**, so the console is a dead end. Fix access at
  the panel/firewall layer instead.

### Do not reboot prod to "fix" a deploy problem

After a reboot Traefik can come up missing, giving a Cloudflare 521. The documented fix is
Dokploy → **Setup Server**, which runs over SSH — the exact channel that is broken when
you are in this situation. You can turn a working site into a fully-down site with no way
back in.

---

## Incident log

### 2026-08-18 — Port 22 firewalled, deploys silently dead ~2 weeks

**Symptom:** `v0.33.3` tagged and built on 2026-08-05, GitHub Action green, prod still
serving `0.33.2`. Dokploy UI showed `SSH connection error: Timed out while waiting for
handshake` for all three apps. Site fully healthy throughout.

**Cause:** inbound traffic to prod was filtered to web ports only. 80/443 open; 22, 2377
and ICMP all dropped. Dokploy manages exclusively over SSH, so every deployment failed
while the running containers kept serving traffic normally.

**Why it hid for two weeks:** the Action reports success on a fire-and-forget curl (Step 0),
so nothing surfaced the failure. It was noticed only when someone checked the running version.

**What made it findable:** the two-vantage-point port scan. `443` open + `22`/`2377`/ICMP
dropped from *both* a laptop and the Dokploy host meant a firewall, not sshd, and not a
per-IP ban. Timeouts rather than refusals meant DROP, which is Hetzner Cloud Firewall's
default.

**Time sunk on wrong paths:** connection exhaustion / `MaxStartups`, and disk/memory
exhaustion. Both followed from reading the `ssh2` error as "TCP connected, handshake
failed". Neither survived the port scan.

---

### 2026-08-19 — `verify-prod` red on a deploy that actually succeeded

**Symptom:** `v0.33.4` deployed cleanly, but the brand-new "Verify deployed version" step
printed `live='unreachable'` 30 times and failed the run. Prod was serving the expected
`49a81bb36170` the whole time — checking by hand took ten seconds and would have ended the
investigation immediately. **Do that first.**

**Cause: the check, not the deploy.** The step was written as

```bash
payload=$(curl -sS --max-time 10 "$SITE/ht/version/" || echo '')
live=$(printf '%s' "$payload" | sed -n 's/.*"commit": *"\([^"]*\)".*/\1/p')
echo "attempt $attempt/30: live='${live:-unreachable}'"
```

which throws away the HTTP status and the body and collapses **every** distinct failure
into the single word `unreachable`: DNS failure, TCP timeout, a 403 challenge page, a
bare redirect, a 502, and "endpoint returned valid JSON we failed to parse" all print
identically. `-sS` does send curl's own errors to stderr, and the run log had **none** —
so curl exited 0 and got an HTTP response that simply contained no `"commit"`.

**What narrowed it:** the timestamps. `Expecting commit` at `01:19:07.052` and `attempt
1/30` at `01:19:07.108` — 56 ms, and a steady 10.04 s cadence for all 30 attempts against
a 10 s `sleep`. So each curl took ~40 ms and returned *something*. Not a timeout (that
would have been 20 s cadence), not a blackholed route, not slow DNS. The only variable
between CI's failing request and an identical one from a laptop that returned HTTP 200 is
the source IP and the tailnet the deploy job is joined to — both of which sit in front of
Cloudflare. A datacenter-IP bot rule at the edge fits every observation.

**Wrong turn:** `git grep` turns up `except ValueError, TypeError:` in seven files, which
reads as a Python 2 syntax error that would crash the container on boot. It is not.
**PEP 758 made unparenthesized `except` tuples legal in Python 3.14**, which this project
moved to in `f8c5afff`. A stray system `python3.11` will flag those files while the app's
own 3.14 parses them fine. Check with `uv run python`, not whatever `python3` resolves to.

**Fix (`53888393`):**
- Verification moved into its own `verify-prod` job with **no Tailscale**. The deploy job
  joins the tailnet to reach the Dokploy API, and `tailscale up` rewrites the runner's DNS
  and routes; a probe of the *public* internet has no business inheriting that.
- Every attempt now logs `http=`, a slice of the body, and curl's stderr.
- Each attempt probes the public URL **and** the origin via `--resolve`. If only the origin
  answers, the job passes with a `::warning::` saying the edge is blocking CI. A deploy that
  landed should not be reported as a deploy that failed.

**Confirmed** by `probe-prod.yml` (run 32214487007, from Azure `mexicocentral`, egress
`158.23.19.40`):

```
--- edge, no tailscale
exit=0 http=403 ip=172.67.166.149 total=0.110232s size=5268
body:   <!DOCTYPE html>...<title>Just a moment...</title>
  cf-mitigated: challenge
--- origin, no tailscale
exit=0 http=200  body: {"version": "0.33.4", "commit": "49a81bb36170"}
```

A Cloudflare **managed challenge**: HTTP 403 and a 5268-byte interstitial that the old
`sed` happily searched for `"commit"`, found nothing in, and reported as `unreachable`.
Tailscale was a red herring — the on-tailnet probe returned byte-identical results, so
splitting the job out was hygiene, not the fix.

**`cf-mitigated: challenge` is the header to grep for.** Any Cloudflare-fronted endpoint
polled from CI can hit this; runner egress IPs are datacenter IPs and score badly.

**Optionally** exempt `/ht/version/` at the edge, but do not count on it: if the challenge
comes from **Bot Fight Mode** (free plan) it cannot be scoped to a path — WAF skip rules,
configuration rules and page rules all fail to exempt it, and the only lever is turning
BFM off zone-wide. Verifying against the origin sidesteps the whole question and is more
correct anyway: the assertion you actually want is "the container is serving the new
build", not "Cloudflare is in a good mood".

---

## Follow-ups worth doing

- [ ] Make `deploy-prod.yml` fail loudly: capture the Dokploy API response, fail on
      non-2xx, and poll deployment status instead of `sleep 60`.
- [x] Add a post-deploy smoke check asserting the live version matches the tag.
      Done in `d1de60d0`, made trustworthy in `53888393` (2026-08-19 incident).
- [ ] Ask Collin to enable Tailscale SSH on the Dokploy node.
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
