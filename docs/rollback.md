# PayLink Rollback Guide

Use either option below if a deployment on `main` fails or becomes unhealthy.

## Option 1: Roll Back to a Previous Git Tag

1. Fetch tags and check out the last known good tag (for example `phase-1` or an earlier release tag):
   ```bash
   git fetch --tags
   git tag -l
   git checkout <previous-tag>
   ```
2. Rebuild and restart the stack:
   ```bash
   docker compose up -d --build
   ```

## Option 2: Roll Back Using a Previous Docker Image

If a previous `paylink-app:<sha>` image is already built on the host:

```bash
docker images paylink-app
docker tag paylink-app:<previous-sha> paylink-app:latest
docker compose up -d --no-build app
```

## Verify Health After Rollback

Confirm all containers are running and `/health` returns HTTP `200`:

```bash
docker compose ps
curl -i http://localhost:8000/health
```
