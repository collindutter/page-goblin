# Incident log

One file per incident. Newest first.

**These are history, not triage.** When something is broken *right now*, start from the
runbook for that class of problem — it is ordered by cheapest-discriminating-test-first.
The incidents here are what those runbooks were written from; read one when the symptom
in front of you matches its symptom, or when you want to know why a check exists.

| Date | Incident | Class | Runbook |
|---|---|---|---|
| 2026-08-19 | [`verify-prod` red on a deploy that actually succeeded](2026-08-19-verify-prod-false-failure.md) | CI check failure | [deploy](../deploy-troubleshooting.md) |
| 2026-08-18 | [Port 22 firewalled, deploys silently dead ~2 weeks](2026-08-18-prod-port-22-firewalled.md) | Deploy failure / network | [deploy](../deploy-troubleshooting.md) |
| 2026-08-18 | [TablePlus cannot reach prod Postgres](2026-08-18-prod-postgres-unreachable-from-tableplus.md) | DB access / network | [prod db access](../prod-database-access.md) |
| 2026-02-18 | [Postgres container stuck: "port is already allocated"](2026-02-18-postgres-port-already-allocated.md) | DB / host resources | [deploy](../deploy-troubleshooting.md) |
| 2026-02-11 | [Dokploy 0.27.0 deployments silently no-op](2026-02-11-dokploy-0.27.0-deploy-bug.md) | Deploy failure / control plane | [deploy](../deploy-troubleshooting.md) |

## Adding an incident

1. Name the file `YYYY-MM-DD-<what-broke>.md`, dated by when it was *diagnosed*. Name it
   for the class of problem, not the release or ticket — a newcomer should be able to tell
   from the filename whether to open it.
2. Open with the same header block the others use: `**Class:**`, `**Triage runbook:**`,
   and `**Related:**` links to sibling incidents that share a cause.
3. Write it for whoever hits this at 2am: symptom, cause, what *made it findable*, and the
   wrong turns with why they were wrong. Dead ends are the expensive part.
4. Add a row here **and** in the incident-log table of the relevant runbook.
5. If the incident taught a new diagnostic, put that in the **runbook**, not here. The
   runbook is what gets read under pressure; this file is the archive.
