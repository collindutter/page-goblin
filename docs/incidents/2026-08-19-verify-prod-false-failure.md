# 2026-08-19 — `verify-prod` red on a deploy that actually succeeded

**Class:** CI check failure (not a deploy failure)
**Triage runbook:** [`../deploy-troubleshooting.md`](../deploy-troubleshooting.md) — Step 0.5
decides whether the deploy or the *check* is what broke.

---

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

