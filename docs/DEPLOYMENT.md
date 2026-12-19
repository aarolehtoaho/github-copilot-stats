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
