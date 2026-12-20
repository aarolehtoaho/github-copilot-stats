# Deployment

## Docker Compose

1. Copy `.env.example` to `.env` and replace placeholders.
2. Copy `config/config.example.yml` to `config/config.yml`.
3. Build and start the service:

```bash
docker compose up -d --build
curl http://localhost:8000/health
curl http://localhost:8000/ready
```

The SQLite database is stored in the `copilot_stats_data` named volume. Use HTTPS through a reverse proxy in production.

Initialize storage before checking readiness or requesting a live card:

```bash
docker compose exec copilot-stats alembic upgrade head
docker compose exec copilot-stats python -m scripts.sync_once
```

The collector CLI is for polling providers. OTel deployments receive authenticated
delta metrics instead. Collection is not an automatic web-startup task. `/health` remains
available without storage; `/ready` returns `503` for an inaccessible or unmigrated database.
