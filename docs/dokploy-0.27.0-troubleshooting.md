# Dokploy 0.27.0 Deployment Bug - Troubleshooting Log

**Date:** 2026-02-11
**Dokploy Version:** 0.27.0
**Issue:** Deployments silently fail after upgrading to 0.27.0

## Symptoms

After upgrading to Dokploy 0.27.0:
- CD pipeline reports success but no new deployment is created
- Clicking "Deploy" in Dokploy UI shows "Application deployed successfully" but nothing happens
- No new pods/containers are actually created

## Root Cause

A bug in Dokploy 0.27.0 corrupts the SSH URL when connecting to remote servers. In the logs:

```
(node:53) [DEP0170] DeprecationWarning: The URL ssh:5.78.77.216:225.78.77.216 is invalid.
```

The pattern: `ssh:` + IP + `:` + port + IP = `ssh:5.78.77.216:225.78.77.216`

The port `22` is being concatenated with the IP address, creating `225.78.77.216`. This is a string concatenation bug in Dokploy's SSH URL builder.

### Additional Errors in Logs

All deployment-related SSH operations fail:
- `SSH connection error: Error: Not connected`
- `SSH connection error: Error: Timed out while waiting for handshake`
- `SSH connection error: Error: Connection lost before handshake`
- `Execution error: Error: Unable to exec`
- `Execution error: Error: Unable to request a pseudo-terminal`

## Attempted Fix: Downgrade to 0.26.0

### Step 1: Update Docker Service

```bash
docker service update --image dokploy/dokploy:v0.26.0 dokploy
```

### Problem 1: Password Authentication Failed

```
Migration failed Error [PostgresError]: password authentication failed for user "dokploy"
```

The 0.26.0 container couldn't read the Postgres password. Dokploy 0.27.0 uses Docker secrets:
```
POSTGRES_PASSWORD_FILE=/run/secrets/postgres_password
```

### Attempted Fixes for Password Issue

1. Added password directly as env var:
   ```bash
   docker service update --env-add POSTGRES_PASSWORD=<password> dokploy
   ```

2. Added DATABASE_URL:
   ```bash
   docker service update --env-add DATABASE_URL="postgres://dokploy:<password>@dokploy-postgres:5432/dokploy" dokploy
   ```

3. Removed the file-based password config:
   ```bash
   docker service update --env-rm POSTGRES_PASSWORD_FILE dokploy
   ```

### Problem 2: Schema Mismatch

After fixing password auth, hit a new error:
```
Main Server Error Error [PostgresError]: column member_user.serverIp does not exist
```

**This is a breaking issue**: 0.27.0 added new database columns that 0.26.0 doesn't understand. The database was migrated forward to 0.27.0's schema, making downgrade impossible without risky database rollback.

## Resolution

Downgrading is not viable. Reverted to 0.27.0 and restored original config:

```bash
docker service update \
  --env-rm POSTGRES_PASSWORD \
  --env-rm DATABASE_URL \
  --env-add POSTGRES_PASSWORD_FILE=/run/secrets/postgres_password \
  --image dokploy/dokploy:v0.27.0 \
  dokploy
```

## Useful Debugging Commands

```bash
# Check Dokploy service logs
docker service logs dokploy --tail 50

# List services
docker service ls

# Inspect service env vars
docker service inspect dokploy --format '{{range .Spec.TaskTemplate.ContainerSpec.Env}}{{println .}}{{end}}'

# Get container name for swarm service
docker ps --filter "name=dokploy-postgres" --format "{{.Names}}"

# Execute commands in swarm service container
docker exec $(docker ps -q -f name=dokploy-postgres) <command>

# Check postgres password from secret
docker exec $(docker ps -q -f name=dokploy-postgres) cat /run/secrets/postgres_password

# Test postgres connection from dokploy container
docker exec $(docker ps -q -f name=dokploy.1) psql "postgres://dokploy:<password>@dokploy-postgres:5432/dokploy" -c 'SELECT 1'

# Force service update
docker service update --force dokploy

# Check docker secrets
docker secret ls
docker secret inspect postgres_password
```

## Additional Issue: Server Overload During Deploys

### Symptoms
- CPU spikes to 150-200% during deploys
- Disk throughput spikes dramatically
- Server becomes unresponsive, Dokploy can't connect to get logs

### Root Cause
All 3 apps (web, worker, scheduler) were deploying simultaneously. Combined with "Start First" update strategy (which briefly runs 2 containers per service), this overwhelmed the CPX11 server (2 shared vCPU, 2GB RAM).

### Fix
Staggered deploys in GitHub Actions with 60-second delays between each app:

```yaml
- name: Deploy web app
  run: |
    curl -X POST ...
    sleep 60

- name: Deploy worker
  run: |
    curl -X POST ...
    sleep 60

- name: Deploy scheduler
  run: |
    curl -X POST ...
```

Updated files:
- `.github/workflows/deploy-prod.yml`
- `.github/workflows/deploy-dev.yml`

### Other Observations
- Docker images are 754MB (includes Node.js for Tailwind CSS in final stage)
- Multi-stage builds are already in use
- "Start First" update strategy is correct for zero-downtime but doubles resources temporarily

---

## Database Verification

The server configuration in the database is **correct**:

```sql
SELECT serverId, name, ipAddress, port FROM server;

       serverId        |       name       |  ipAddress   | port
-----------------------+------------------+--------------+------
 5gecyObMM-N8wUx9zcBMi | Book Club Prod   | 5.78.77.216  |   22
 e_ghonTVFf35lR-OfgCbr | Book Club Dev    | 5.78.191.224 |   22
```

This confirms the bug is in **Dokploy 0.27.0's code**, not data corruption. The SSH URL construction logic is broken:

```
Correct:  ssh://5.78.77.216:22
Actual:   ssh:5.78.77.216:225.78.77.216
Pattern:  ssh: + IP + : + port + IP
```

**There is no workaround** - this is a compiled code bug.

---

## Temporary Workaround: Manual Deploys

Until Dokploy fixes this, deploy manually on your remote servers:

```bash
# SSH into remote server
ssh root@5.78.77.216

# Update services manually
docker service update --image ghcr.io/collindutter/page-goblin:latest page-goblin-web-<id>
docker service update --image ghcr.io/collindutter/page-goblin:latest page-goblin-worker-<id>
docker service update --image ghcr.io/collindutter/page-goblin:latest page-goblin-scheduler-<id>
```

To find service names:
```bash
docker service ls | grep page-goblin
```

---

## Update: 2026-02-13 - Issue Self-Resolved

### What Happened
After another incident where the dev server became completely unresponsive (100% CPU/disk), we force-rebooted via Hetzner console and investigated the SSH URL issue again.

### Resolution
The SSH connection issue **resolved itself** after cycling versions:
1. Attempted downgrade to v0.26.1 → Failed (password auth issue, same as v0.26.0)
2. Upgraded back to v0.27.0
3. SSH connections started working again

The malformed URL warning may still appear in logs but is no longer causing connection failures. Possibly:
- Transient network issue between Dokploy and dev server
- Some internal state cleared during the version cycling
- Connection pooling/caching reset

### Issue: Traefik Missing After Reboot (521 Error)

If you get a Cloudflare 521 error after a server reboot:

1. Check if Traefik is running: `docker service ls | grep traefik`
2. If missing, go to **Dokploy UI → Servers → [Your Server] → "Setup Server"**
3. This redeploys Traefik and restores routing

### Additional Finding: Stale Queued Deployments
When upgrading back to v0.27.0, old deployments (5+ commits behind) triggered automatically. The "Clear deployment queues" action may not fully clear all pending work.

### Recommended Resource Limits for CPX11 (2 vCPU, 2GB RAM)

Configure these in Dokploy → Application → Resources:

| Service | Memory Limit | Memory Reservation | CPU Limit | CPU Reservation |
|---------|-------------|-------------------|-----------|-----------------|
| Web (per replica) | 512MB (536870912) | 256MB (268435456) | 1.0 (1000000000) | 0.25 (250000000) |
| Worker (per replica) | 256MB (268435456) | 128MB (134217728) | 0.5 (500000000) | 0.25 (250000000) |
| Scheduler | 256MB (268435456) | 128MB (134217728) | 0.5 (500000000) | 0.1 (100000000) |
| Redis | 64MB (67108864) | 32MB (33554432) | 0.25 (250000000) | 0.1 (100000000) |
| PostgreSQL | 512MB (536870912) | 128MB (134217728) | 1.0 (1000000000) | 0.25 (250000000) |

Values in parentheses are bytes/nanocpus for Dokploy UI.

### Additional Useful Commands

```bash
# Get Dokploy container logs (swarm naming)
docker logs $(docker ps -q -f name=dokploy.1) --tail 200

# Backup Dokploy DB before risky changes
docker exec <postgres-container> pg_dump -U dokploy dokploy > ~/dokploy_backup_$(date +%Y%m%d).sql

# Check server config in DB
docker exec <postgres-container> psql -U dokploy -d dokploy -c "SELECT * FROM server;"
```

---

## GitHub Issue to File

### Title
[Bug] SSH URL incorrectly constructed in 0.27.0 - remote deployments silently fail

### Body
```markdown
## Description
After upgrading to 0.27.0, all deployments to remote servers silently fail. The UI shows "deployed successfully" but no deployment actually occurs.

## Bug Details
The SSH URL is being malformed when connecting to remote servers. In Dokploy logs:

```
(node:53) [DEP0170] DeprecationWarning: The URL ssh:5.78.77.216:225.78.77.216 is invalid.
```

The port number is being concatenated with the IP address instead of being used as the port:
- **Expected:** `ssh://5.78.77.216:22`
- **Actual:** `ssh:5.78.77.216:225.78.77.216`
- **Pattern:** `ssh:` + IP + `:` + port + IP

This affects all remote servers. The bug is in the URL construction code, not the data.

## Database Verification
The server table contains correct data:
```sql
SELECT name, ipAddress, port FROM server;

       name       |  ipAddress   | port
------------------+--------------+------
 Book Club Prod   | 5.78.77.216  |   22
 Book Club Dev    | 5.78.191.224 |   22
```

## Resulting Errors
All SSH operations fail with:
- `SSH connection error: Error: Not connected`
- `SSH connection error: Error: Timed out while waiting for handshake`
- `Execution error: Error: Unable to exec`
- `Execution error: Error: Unable to request a pseudo-terminal`

## Environment
- **Dokploy version:** 0.27.0
- **Previous working version:** 0.26.x (confirmed working before upgrade)
- **Server OS:** Ubuntu on Hetzner
- **Remote server setup:** Standard setup via Dokploy UI

## Reproduction Steps
1. Upgrade to Dokploy 0.27.0
2. Attempt to deploy any application to a remote server
3. Observe "deployed successfully" message but no actual deployment
4. Check `docker service logs dokploy` for the malformed SSH URL warning

## Notes
- Downgrading to 0.26.0 is not possible due to database schema changes (new `member_user.serverIp` column added in 0.27.0)
- The Dokploy UI shows correct server configuration (IP and port 22)
- This appears to be a string concatenation bug in the SSH connection code
```
