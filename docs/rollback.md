# PayLink Rollback Guide

Use this guide if a deployment on `main` fails or becomes unhealthy.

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

## Verify Health After Rollback

Confirm all containers are running and `/health` returns HTTP `200`:

```bash
docker compose ps
curl -i http://localhost:8000/health
```

## Return to Normal

Checking out a tag or commit leaves you in a detached HEAD state. When the problem is fixed on `main`, go back:

```
git checkout main
docker compose up -d --build
```

Then check `/health` again.

## Database Note

Rolling back the code does not undo database migrations. If the bad release added a migration, downgrade it before rolling back the code (for example `alembic downgrade -1`, if you use Alembic).
