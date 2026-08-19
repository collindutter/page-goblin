# 2026-08-18 — Port 22 firewalled, deploys silently dead ~2 weeks

**Class:** deploy failure / host network access
**Triage runbook:** [`../deploy-troubleshooting.md`](../deploy-troubleshooting.md)
**Related:** [`2026-08-18-prod-postgres-unreachable-from-tableplus.md`](2026-08-18-prod-postgres-unreachable-from-tableplus.md)
— same firewall, same DROP-not-REJECT signature, same two-vantage-point port scan as the
diagnostic.

---

**Symptom:** `v0.33.3` tagged and built on 2026-08-05, GitHub Action green, prod still
serving `0.33.2`. Dokploy UI showed `SSH connection error: Timed out while waiting for
handshake` for all three apps. Site fully healthy throughout.

**Cause:** inbound traffic to prod was filtered to web ports only. 80/443 open; 22, 2377
and ICMP all dropped. Dokploy manages exclusively over SSH, so every deployment failed
while the running containers kept serving traffic normally.

**Why it hid for two weeks:** the Action reports success on a fire-and-forget curl (see Step 0 of the [deploy runbook](../deploy-troubleshooting.md)),
so nothing surfaced the failure. It was noticed only when someone checked the running version.

**What made it findable:** the two-vantage-point port scan. `443` open + `22`/`2377`/ICMP
dropped from *both* a laptop and the Dokploy host meant a firewall, not sshd, and not a
per-IP ban. Timeouts rather than refusals meant DROP, which is Hetzner Cloud Firewall's
default.

**Time sunk on wrong paths:** connection exhaustion / `MaxStartups`, and disk/memory
exhaustion. Both followed from reading the `ssh2` error as "TCP connected, handshake
failed". Neither survived the port scan.
