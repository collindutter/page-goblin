# Deployment Setup

## GitHub Actions CI/CD Pipeline

This project uses GitHub Actions to automatically build and deploy to Dokploy whenever code is pushed to the `main` branch.

## Required GitHub Secrets

You must configure the following secrets in your GitHub repository (Settings → Secrets and variables → Actions → New repository secret):

### Dokploy Configuration
- **`DOKPLOY_URL`**: Your Dokploy instance URL (e.g., `https://dokploy.example.com`)
- **`DOKPLOY_API_KEY`**: API key for Dokploy authentication
  - Generate in Dokploy: Settings → API → Generate API Key
- **`DOKPLOY_APP_ID`**: Your application ID in Dokploy
  - Find in Dokploy: Navigate to your application → Copy ID from URL or settings

## Workflow Overview

The workflow (`.github/workflows/deploy.yml`) performs the following steps:

1. **Checkout code**: Clones the repository
2. **Docker login**: Authenticates with GitHub Container Registry using `GITHUB_TOKEN`
3. **Build metadata**: Generates image tags (latest + commit SHA)
4. **Build and push**: Builds the Docker image and pushes to `ghcr.io`
5. **Trigger deployment**: Calls Dokploy API to deploy the new image

## Image Tagging Strategy

Images are tagged with:
- `main-<git-sha>`: Unique tag for each commit on main branch
- `latest`: Always points to the most recent main branch build

## Manual Deployment Trigger

You can manually trigger a deployment using the Dokploy API:

```bash
curl -X POST \
'https://<your-dokploy-domain>/api/trpc/application.deploy' \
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
