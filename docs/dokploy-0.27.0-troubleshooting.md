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

## GitHub Issue to File

### Title
SSH URL incorrectly constructed in 0.27.0 - deployments silently fail

### Body
```markdown
## Description
After upgrading to 0.27.0, all deployments to remote servers silently fail. The UI shows "deployed successfully" but no deployment actually occurs.

## Root Cause
The SSH URL is being malformed. In logs:
```
(node:53) [DEP0170] DeprecationWarning: The URL ssh:5.78.77.216:225.78.77.216 is invalid.
```

The port number is being concatenated with the IP address:
- Expected: `ssh://5.78.77.216:22`
- Actual: `ssh:5.78.77.216:225.78.77.216` (port `22` + IP `5.78.77.216` = `225.78.77.216`)

## Server Configuration
- IP: 5.78.77.216
- Port: 22
- Configuration appears correct in Dokploy UI (Settings > Servers)

## Environment
- Dokploy version: 0.27.0
- Previous working version: 0.26.x
- Server: Ubuntu on Hetzner

## Additional Errors
All SSH operations fail with:
- `SSH connection error: Error: Not connected`
- `SSH connection error: Error: Timed out while waiting for handshake`
- `Execution error: Error: Unable to exec`

## Notes
- Downgrading to 0.26.0 is not possible due to database schema changes (new `member_user.serverIp` column)
- The SSH URL bug appears to be a string concatenation issue in the remote server connection code
```
