#!/usr/bin/env bash
# Layered read-only reachability check for pagegoblin.club production.
#
# Changes nothing. Safe to run at any time, including mid-incident.
# Every value here is sourced from docs/prod-database-access.md and
# docs/deploy-troubleshooting.md — keep them in sync.
#
# Usage: .claude/skills/triage-prod/check.sh

PROD_IP="5.78.77.216"
SITE="https://pagegoblin.club"
VERSION_PATH="/ht/version/"
JUMP="root@dokploy.tail377a07.ts.net"
PROD_TS="book-club-prod"

pass() { printf '  \033[32mPASS\033[0m  %s\n' "$1"; }
fail() { printf '  \033[31mFAIL\033[0m  %s\n' "$1"; }
info() { printf '  ----  %s\n' "$1"; }
hdr()  { printf '\n\033[1m%s\033[0m\n' "$1"; }

# macOS has no coreutils `timeout`; nc's -G (connect timeout) and -w do the job.
probe() { nc -z -G 6 -w 6 "$1" "$2" >/dev/null 2>&1; }

FINDINGS=()

hdr "Layer 1: DNS"
EDGE_IPS=$(dig +short pagegoblin.club A | tr '\n' ' ')
if [ -z "$EDGE_IPS" ]; then
  fail "pagegoblin.club does not resolve"
  FINDINGS+=("DNS resolution failed — stop here, nothing downstream is meaningful.")
else
  pass "pagegoblin.club -> $EDGE_IPS"
  case "$EDGE_IPS" in
    *"$PROD_IP"*)
      info "resolves straight to the origin — Cloudflare proxying is OFF"
      FINDINGS+=("DNS points at the origin, not Cloudflare. Expected 104.x / 172.67.x edge IPs.") ;;
    *) info "Cloudflare edge IPs, as expected" ;;
  esac
fi

hdr "Layer 2: TCP to origin $PROD_IP (from this machine)"
# Documented steady state: 443 open to the world; 22 scoped to the Dokploy host;
# 5432 and 6379 never open. A laptop seeing 22/5432 closed is HEALTHY, not broken.
probe "$PROD_IP" 443 && pass "443 open" || {
  fail "443 closed"
  FINDINGS+=("443 unreachable from here — server down or network outage. Check the Hetzner console.")
}
probe "$PROD_IP" 80 && pass "80 open" || info "80 closed (only matters if you expect an HTTP->HTTPS redirect)"

if probe "$PROD_IP" 22; then
  info "22 open from here — NOT the documented steady state"
  FINDINGS+=("Port 22 is open to this machine. It is supposed to be scoped to the Dokploy host (46.62.201.115). Check the Hetzner firewall for a stray 0.0.0.0/0 rule.")
else
  pass "22 closed from here (expected — scoped to the Dokploy host)"
fi

if probe "$PROD_IP" 5432; then
  fail "5432 OPEN — the production database is exposed to the internet"
  FINDINGS+=("SECURITY: Postgres 5432 is reachable. Remove the Hetzner allow rule and tunnel instead — see docs/prod-database-access.md.")
else
  pass "5432 closed (expected — tunnel to it, never open it)"
fi

if probe "$PROD_IP" 6379; then
  fail "6379 OPEN — Redis is exposed and has NO PASSWORD"
  FINDINGS+=("SECURITY: passwordless Redis is reachable from the internet. Close 6379 in the Hetzner firewall immediately.")
else
  pass "6379 closed (expected)"
fi

hdr "Layer 3: HTTP through the Cloudflare edge"
EDGE_HDRS=$(curl -sS -D - -o /dev/null --max-time 15 "$SITE$VERSION_PATH" 2>&1)
EDGE_CODE=$(printf '%s' "$EDGE_HDRS" | awk '/^HTTP/{c=$2} END{print c}')
EDGE_BODY=$(curl -sS --max-time 15 "$SITE$VERSION_PATH" 2>/dev/null)
if printf '%s' "$EDGE_HDRS" | grep -qi 'cf-mitigated'; then
  fail "edge returned HTTP ${EDGE_CODE:-?} with a cf-mitigated header"
  info "$(printf '%s' "$EDGE_HDRS" | grep -i 'cf-mitigated')"
  FINDINGS+=("Cloudflare is challenging this client. THIS IS NOT A FAILED DEPLOY. If CI hit this, the release probably shipped fine — confirm against the origin in Layer 4. Bot Fight Mode cannot be scoped to a path, so verify origin-side rather than trying to exempt the URL.")
elif [ "$EDGE_CODE" = "200" ]; then
  pass "edge HTTP 200"
  info "body: $EDGE_BODY"
else
  fail "edge HTTP ${EDGE_CODE:-no response}"
  info "body: $(printf '%s' "$EDGE_BODY" | head -c 200)"
  case "$EDGE_CODE" in
    521|522|523)
      FINDINGS+=("Cloudflare $EDGE_CODE means the edge cannot reach the origin. Traefik is likely down — a known post-reboot state on prod. Do NOT reboot prod to fix it; that is how this becomes unrecoverable.") ;;
    *)
      FINDINGS+=("Edge returned $EDGE_CODE. Compare against the origin result below before blaming the deploy.") ;;
  esac
fi

hdr "Layer 4: HTTP straight at the origin (bypasses Cloudflare)"
# The origin cert is publicly valid — if you reach for -k, Traefik is serving the
# wrong cert and that is its own problem.
ORIGIN_BODY=$(curl -sS --max-time 15 --resolve "pagegoblin.club:443:$PROD_IP" "$SITE$VERSION_PATH" 2>&1)
ORIGIN_CODE=$(curl -sS -o /dev/null -w '%{http_code}' --max-time 15 --resolve "pagegoblin.club:443:$PROD_IP" "$SITE$VERSION_PATH" 2>/dev/null)
if [ "$ORIGIN_CODE" = "200" ]; then
  pass "origin HTTP 200"
  info "body: $ORIGIN_BODY"
  LIVE_VERSION=$(printf '%s' "$ORIGIN_BODY" | sed -n 's/.*"version": *"\([^"]*\)".*/\1/p')
  LIVE_COMMIT=$(printf '%s' "$ORIGIN_BODY" | sed -n 's/.*"commit": *"\([^"]*\)".*/\1/p')
  info "live version=${LIVE_VERSION:-?} commit=${LIVE_COMMIT:-?}"
  if [ "$EDGE_CODE" != "200" ]; then
    FINDINGS+=("Origin serves fine, edge does not. The container is healthy and the deploy landed. This is an edge problem, not a release problem.")
  fi
else
  fail "origin HTTP ${ORIGIN_CODE:-no response}"
  info "$(printf '%s' "$ORIGIN_BODY" | head -c 300)"
  FINDINGS+=("The origin itself is not serving. This is a real application/container problem — go to docs/deploy-troubleshooting.md Step 1.")
fi

hdr "Layer 5: second vantage point (Dokploy host, over Tailscale)"
if ! command -v tailscale >/dev/null 2>&1; then
  info "tailscale not installed — skipping. One vantage point cannot separate a firewall from a per-IP ban."
elif ! tailscale status 2>/dev/null | grep -q dokploy; then
  info "Dokploy node not visible on the tailnet — skipping (run 'tailscale up' first)."
  FINDINGS+=("Could not check from the Dokploy host. If any port above looks wrong, re-run after connecting to Tailscale — one vantage point cannot separate a firewall from a per-IP ban.")
else
  pass "Dokploy node visible on the tailnet"
  ssh -o ConnectTimeout=8 -o BatchMode=yes "$JUMP" "
    for p in 22 80 443 2377; do
      timeout 5 bash -c \"cat < /dev/null > /dev/tcp/$PROD_IP/\$p\" 2>/dev/null \
        && echo \"prod:\$p OPEN\" || echo \"prod:\$p FAIL\"
    done
  " 2>&1 | sed 's/^/  ----  /' || {
    fail "cannot SSH to the Dokploy host"
    FINDINGS+=("The Dokploy host is unreachable over Tailscale. Every path to prod goes through it — fix this before anything else.")
  }
  info "22 OPEN here + closed from your laptop = the documented healthy state"
  info "22 FAIL here too = the Hetzner rule for 22 was dropped; see deploy-troubleshooting.md Step 3"
  info "2377 FAIL on its own is fine — Dokploy manages prod over SSH, not Swarm-to-Swarm."
  info "It only matters as corroboration when 22 is also FAIL (that pairing means a firewall)."
fi

hdr "Layer 6: prod on the tailnet"
if ! command -v tailscale >/dev/null 2>&1; then
  info "tailscale not installed — skipping."
elif tailscale status 2>/dev/null | grep -E "[[:space:]]$PROD_TS[[:space:]]" | grep -q offline; then
  fail "$PROD_TS is offline on the tailnet"
  FINDINGS+=("Prod is off the tailnet, so 'ssh root@$PROD_TS' will not work. Usually an expired node key. See 'Prod dropped off the tailnet' in docs/prod-database-access.md.")
elif ! tailscale status 2>/dev/null | grep -qE "[[:space:]]$PROD_TS[[:space:]]"; then
  info "$PROD_TS not visible — is this machine on the tailnet, and is prod added to it?"
  info "Without it, use the service terminals in Dokploy (docs/prod-database-access.md)."
elif ssh -o ConnectTimeout=8 -o BatchMode=yes "root@$PROD_TS" true 2>/dev/null; then
  pass "ssh root@$PROD_TS works"
else
  fail "$PROD_TS is online but SSH failed"
  FINDINGS+=("Prod is on the tailnet but rejected SSH. Check that this machine's key is in prod's /root/.ssh/authorized_keys.")
fi

hdr "Verdict"
if [ ${#FINDINGS[@]} -eq 0 ]; then
  printf '  Every layer matches the documented healthy state.\n'
  printf '  If a deploy still looks broken, the containers are serving but Dokploy may not\n'
  printf '  have shipped the new image. Check the running tag, not the GitHub Action:\n'
  printf "    ssh root@$PROD_TS 'docker service ls | grep page-goblin'\n"
else
  for f in "${FINDINGS[@]}"; do printf '  * %s\n' "$f"; done
fi
printf '\n'
