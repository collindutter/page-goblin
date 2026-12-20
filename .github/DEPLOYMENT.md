# Deployment Setup

## GitHub Actions CI/CD Pipeline

This project uses GitHub Actions to build and deploy to Dokploy on each release. A release is a version bump pushed to `main` (Auto Release tags it and deploys), or a `vX.Y.Z` tag pushed by hand. See [docs/releasing.md](../docs/releasing.md).

## Required GitHub Secrets

You must configure the following secrets in your GitHub repository (Settings → Secrets and variables → Actions → New repository secret):

### Tailscale Configuration
- **`TS_OAUTH_CLIENT_ID`**: Tailscale OAuth client ID
  - Generate at: https://login.tailscale.com/admin/settings/oauth
  - Create a new OAuth client with the `devices:write` scope
- **`TS_OAUTH_SECRET`**: Tailscale OAuth client secret
  - Generated when creating the OAuth client
  - Copy immediately as it won't be shown again

### Dokploy Configuration
- **`DOKPLOY_URL`**: Your Dokploy instance URL on the Tailscale network
  - Can be a Tailscale hostname (e.g., `http://dokploy-server:3000`) or MagicDNS name
- **`DOKPLOY_API_KEY`**: API key for Dokploy authentication
  - Generate in Dokploy: Settings → API → Generate API Key
- **`DOKPLOY_APP_ID`**: Your application ID in Dokploy
  - Find in Dokploy: Navigate to your application → Copy ID from URL or settings

## Workflow Overview

The deploy workflow (`.github/workflows/deploy-prod.yml`, started by a tag push or called by `.github/workflows/auto-release.yml`) performs the following steps:

1. **Checkout code**: Clones the repository
2. **Docker login**: Authenticates with GitHub Container Registry using `GITHUB_TOKEN`
3. **Build metadata**: Generates image tags (latest + commit SHA)
4. **Build and push**: Builds the Docker image and pushes to `ghcr.io`
5. **Connect to Tailscale**: Establishes connection to your Tailscale network with `tag:ci`
6. **Trigger deployment**: Calls Dokploy API over Tailscale to deploy the new image

## Image Tagging Strategy

Images are tagged with:
- `main-<git-sha>`: Unique tag for each commit on main branch
- `latest`: Always points to the most recent main branch build

## Tailscale Network Access

The workflow connects to your Tailscale network before triggering deployment, allowing secure communication with private Dokploy instances. The GitHub Actions runner is tagged with `tag:ci` in Tailscale.

**Important**: Ensure your Tailscale ACL allows devices with `tag:ci` to access your Dokploy server. Example ACL entry:

```json
{
  "tagOwners": {
    "tag:ci": ["autogroup:admin"]
  },
  "acls": [
    {
      "action": "accept",
      "src": ["tag:ci"],
      "dst": ["<dokploy-server-ip>:*"]
    }
  ]
}
```

## Manual Deployment Trigger

You can manually trigger a deployment using the Dokploy API from within your Tailscale network:

```bash
curl -X POST \
'http://<dokploy-tailscale-hostname>/api/trpc/application.deploy' \
-H 'accept: application/json' \
-H 'x-api-key: YOUR-DOKPLOY-API-KEY' \
-H 'Content-Type: application/json' \
-d '{
  "json": {
    "applicationId": "YOUR-APPLICATION-ID"
  }
}'
```

## GitHub Container Registry

The workflow uses GitHub Container Registry (`ghcr.io`) to store Docker images. Images are automatically pushed to:
```
ghcr.io/<username>/<repository>:latest
ghcr.io/<username>/<repository>:main-<git-sha>
```

The `GITHUB_TOKEN` secret is automatically provided by GitHub Actions and requires no manual configuration. However, you may need to:
1. Enable package creation permissions: Repository Settings → Actions → General → Workflow permissions → Read and write permissions
2. Make the package public: Navigate to the package on GitHub → Package settings → Change visibility

## Production Best Practices

- Configure health checks in Dokploy for automatic rollback on failed deployments
- Monitor deployment logs in GitHub Actions and Dokploy dashboard
- Use GitHub Container Registry to manage image retention policies
- Keep secrets rotated regularly for security
