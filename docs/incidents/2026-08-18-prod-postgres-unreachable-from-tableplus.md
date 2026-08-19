# 2026-08-18 — TablePlus cannot reach prod Postgres

**Class:** database access / host network access
**Triage runbook:** [`../prod-database-access.md`](../prod-database-access.md)
**Related:** [`2026-08-18-prod-port-22-firewalled.md`](2026-08-18-prod-port-22-firewalled.md)

---

**Symptom:** `connection to server at "5.78.77.216", port 5432 failed: Operation timed out`.

**Cause:** working as designed. Hetzner Cloud Firewall permits 80/443 from anywhere and 22
from the Dokploy host only; 5432 was never open and should not be. Verified on the host
that `book-club-database-bwsnxr` (`postgres:15`) was listening on `0.0.0.0:5432` via
docker-proxy the entire time, with no host firewall in play.

**Resolution:** two-hop `ProxyJump` tunnel to `127.0.0.1:15432`, no firewall change. See
the runbook's *Connecting TablePlus* section for the config.

**Related:** the port-22 incident from the same day. Same firewall, same DROP-not-REJECT
signature, same two-vantage-point port scan as the diagnostic. Note that the port-22 fix
from that incident was scoped to the Dokploy host — so **22 timing out from your laptop is
now the expected state**, not a regression.
