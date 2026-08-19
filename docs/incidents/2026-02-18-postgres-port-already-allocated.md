# 2026-02-18 — Postgres container stuck: "port is already allocated"

**Class:** database / host resource exhaustion
**Triage runbooks:** [`../deploy-troubleshooting.md`](../deploy-troubleshooting.md), [`../prod-database-access.md`](../prod-database-access.md)
**Issue:** PostgreSQL container fails to start with "port is already allocated" error

## Symptoms

- PostgreSQL containers stuck in "Created" state (never transition to "Running")
- Multiple containers created every ~5 seconds (Docker Swarm retry loop)
- No container logs available (containers never reach running state)
- Dokploy shows containers as "Created" with no logs to view
- Application unable to connect to database

## Investigation Steps

### 1. Check Container Status

```bash
docker ps -a | grep postgres
```

Output showed multiple containers all in "Created" state, none running.

### 2. Check Service Task History

```bash
docker service ps book-club-database-bwsnxr --no-trunc
```

This revealed the actual error:
```
starting container failed: endpoint join on GW Network failed: driver failed
programming external connectivity on endpoint gateway_xxx: Bind for 0.0.0.0:5432
failed: port is already allocated
```

### 3. Find What's Using the Port

```bash
sudo lsof -i :5432
```

Output:
```
COMMAND    PID USER   FD   TYPE DEVICE SIZE/OFF NODE NAME
docker-pr 1144 root    4u  IPv4   7796      0t0  TCP *:postgresql (LISTEN)
docker-pr 1149 root    4u  IPv6   8954      0t0  TCP *:postgresql (LISTEN)
```

### 4. Verify No Container is Running

```bash
docker ps -a | grep 5432
```

No output - confirmed no container was actually using the port.

## Root Cause

Orphaned `docker-proxy` processes were holding port 5432 with no corresponding container running. This is a Docker edge case where:

1. A previous PostgreSQL container crashed or was killed
2. The container was removed but the docker-proxy process wasn't cleaned up
3. The port binding remained, blocking new containers from starting

## Additional Finding: No Swap Configured

During investigation, we found the server had no swap space:

```bash
free -h
```
```
               total        used        free      shared  buff/cache   available
Mem:           1.9Gi       1.2Gi       151Mi       7.8Mi       750Mi       701Mi
Swap:             0B          0B          0B
```

With only ~700MB available memory and no swap, PostgreSQL may have been OOM-killed, leading to the unclean shutdown that caused the orphaned port binding.

### Added Swap Space (Preventive)

```bash
# Create a 2GB swap file
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile

# Make it permanent
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab

# Verify
free -h
```

## Resolution

### Attempted Fix (Did Not Work)

```bash
# Kill orphaned docker-proxy processes directly
sudo kill 1144 1149
```

This did not release the port binding.

### Working Fix

```bash
# Restart Docker daemon
sudo systemctl restart docker
```

This cleared all orphaned port bindings. PostgreSQL container started successfully after Docker restart.

### Verify Success

```bash
docker ps | grep postgres
docker service logs book-club-database-bwsnxr --tail 20
```

## Useful Diagnostic Commands

```bash
# Check memory and swap
free -h

# View all containers (including non-running)
docker ps -a | grep <service-name>

# Check service task history with full error messages
docker service ps <service-name> --no-trunc

# Find processes using a specific port
sudo lsof -i :<port>

# Check container resource usage
docker stats --no-stream

# View service configuration
docker service inspect <service-name> --pretty

# Restart Docker daemon (clears orphaned bindings)
sudo systemctl restart docker
```

## Prevention

1. **Configure swap space** on servers with limited RAM to prevent OOM kills
2. **Set appropriate resource limits** in Dokploy to prevent memory exhaustion
3. **Monitor container health** to catch issues before they cascade

See [the Dokploy 0.27.0 incident](2026-02-11-dokploy-0.27.0-deploy-bug.md) for recommended resource limits on CPX11 servers.
