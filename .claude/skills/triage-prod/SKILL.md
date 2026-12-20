---
name: triage-prod
description: Diagnose a production connectivity, outage, or deploy failure for pagegoblin.club. Use when prod is unreachable, a deploy appears to have failed, verify-prod is red, SSH or Postgres times out, the site returns a Cloudflare error, or the live version does not match the release tag.
---

# Triage prod

**Measure before theorizing.** Every incident in this repo's history was solved by a
cheap read-only check, and every hour wasted was spent on a plausible theory formed
before that check ran. Connection leaks, `MaxStartups`, disk exhaustion, a Python 2
syntax error — all wrong, all abandoned within a minute of running the layered check.

## Step 1 — Run the check. Do not skip it, do not narrate a hypothesis first.

```bash
.claude/skills/triage-prod/check.sh
```

It walks DNS → TCP → Cloudflare edge → origin → a second vantage point on the Dokploy
host → prod on the tailnet, prints PASS/FAIL per layer, and ends with a verdict naming the past incident that
matches the signature. It changes nothing and is safe to run mid-incident.

Report the output and the verdict **before** proposing a cause.

## Step 2 — Read the result

The healthy steady state is not "everything open". From a laptop it looks like this:

| Port | Expected from a laptop | Why |
|---|---|---|
| 443 | OPEN | public web traffic |
| 22 | **closed** | scoped to the Dokploy host (`46.62.201.115`) only |
| 5432 | **closed** | Postgres is tunnelled to, never exposed |
| 6379 | **closed** | Redis has no password; open here is a security incident |

So `ssh root@5.78.77.216` timing out from your machine is **correct behaviour**, not a
regression. Use `ssh root@book-club-prod` over Tailscale if prod is on your tailnet;
otherwise use the service terminals in the Dokploy dashboard (`docs/prod-database-access.md`).

| Signature | Meaning | Go to |
|---|---|---|
| Edge 403 + `cf-mitigated: challenge`, origin 200 | Cloudflare challenged the client. **The deploy shipped.** | `docs/incidents/2026-08-19-verify-prod-false-failure.md` |
| Edge 521/522, origin also failing | Traefik down, often post-reboot | `docs/deploy-troubleshooting.md`. **Do not reboot prod** |
| 443 open, 22 FAIL from *both* vantage points | Hetzner Cloud Firewall rule for 22 was dropped | `docs/deploy-troubleshooting.md` Step 3, and `docs/incidents/2026-08-18-prod-port-22-firewalled.md` |
| 5432 closed from both | Working as designed | `docs/prod-database-access.md`. Connect over the tailnet, do not open it |
| `book-club-prod` offline or missing on the tailnet | Node key expired, tailscaled logged out, or prod was never added to this tailnet | `docs/prod-database-access.md`, *Prod dropped off the tailnet*; meanwhile use the Dokploy terminal |
| Everything green, but live version ≠ tag | Image built, Dokploy never shipped it | `docs/deploy-troubleshooting.md` Step 0 |
| All layers green | Not connectivity | Dokploy UI → Deployments, container logs |

Historical write-ups are one file per incident under `docs/incidents/`, indexed by
`docs/incidents/README.md`. They are history, not triage — start from a runbook.

**Timeout vs. refusal is the tell.** `Operation timed out` means packets are being
silently dropped — a firewall. `Connection refused` means the packet arrived and nothing
was listening — a service problem. Tool error text routinely conflates these:

- Dokploy's `SSH connection error: Timed out while waiting for handshake` comes from the
  `ssh2` library, whose `readyTimeout` covers **both** the TCP connect and the handshake.
  It is not evidence that TCP connected.
- TablePlus's `Is the server running on that host?` is printed on a timeout, when the
  server was running the whole time.

## Step 3 — Confirm what is actually live before believing a release shipped

A green "Deploy to Production" Action only proves the image built and pushed.
`deploy-prod.yml` fires a `curl -X POST` and sleeps; it never reads the response. An
outage hid for two weeks behind a green checkmark.

```bash
curl -sS https://pagegoblin.club/ht/version/; echo                    # through the edge
curl -sS --resolve pagegoblin.club:443:5.78.77.216 \
  https://pagegoblin.club/ht/version/; echo                           # at the origin
```

To see what *CI* sees — different egress IP, different bot score — run the probe
workflow. It deploys nothing and takes about 20 seconds:

```bash
gh workflow run probe-prod.yml
```

Report the run URL. **Do not poll it in a loop**; check it once, after it has had time to
finish.

## Ground rules

- **Blocked on access is a stop-and-ask, not a puzzle.** Missing Tailscale, a missing SSH
  key, unauthenticated `gh` — say in one line exactly what you need and stop. Do not retry
  auth, reload the environment, or hunt for a workaround.
- **Never open a port to fix this.** Adding a Hetzner allow rule for 5432 exposes the
  production database permanently so one desktop app can skip a tunnel. Same reasoning
  reaches passwordless Redis next time.
- **Never reboot prod to fix a deploy problem.** Traefik can come back missing, and the
  documented recovery runs over SSH — the exact channel that is already broken.
- **Read-only until told otherwise.** Report the diagnosis and the proposed fix; let the
  user approve panel or firewall changes.
- Keep it terse: the check output, the matching signature, the one thing to do next.

## Access map

| Thing | Value |
|---|---|
| Prod host | Dokploy server **Book Club Prod** (project Page Goblin → production), public `5.78.77.216`, Dokploy serverId `5gecyObMM-N8wUx9zcBMi`; `root@book-club-prod` once it is on your tailnet |
| Management commands | Dokploy → Page Goblin → production → Web → terminal: `cd /app && ./.venv/bin/python src/manage.py <command>` |
| Dokploy host | `root@dokploy` on the tailnet only, public `46.62.201.115` |
| Site | `https://pagegoblin.club`, version endpoint `/ht/version/` |

Your laptop key works on both hosts. Dokploy deploys to prod's public IP over SSH, so the
tailnet being up does not prove deploys can land.

## After the incident

If this took real digging, write it up as a new file in `docs/incidents/` named
`YYYY-MM-DD-short-slug.md` — symptom, cause, what made it findable, and the wrong turns —
then link it from `docs/incidents/README.md` and from the runbook it belongs to. If the
diagnosis changes the triage path, update the runbook and this skill's decision table too.
Those docs are why this skill can be short.
