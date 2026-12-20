# Deployment

## Docker Compose

1. Copy `.env.example` to `.env` and replace placeholders.
2. Copy `config/config.example.yml` to `config/config.yml`.
3. For personal billing or organization/enterprise polling, build and start:

```bash
docker compose --profile polling up -d --build
curl http://localhost:8000/health
curl http://localhost:8000/ready
```

For OpenTelemetry, use `docker compose up -d --build` without the polling profile.
Enable the receiver in YAML; telemetry is written durably by HTTP ingestion, not a worker.
Do not run the polling profile in OTel mode.

Compose runs the one-shot migration service before starting web/worker processes.
The public configuration is mounted read-only. Both processes share the
`copilot_stats_data` named volume; the web process never polls GitHub. The polling
worker collects immediately when due, then uses the persisted attempt timestamp and
configured provider interval to schedule subsequent attempts, including after restart.
Failed collections retain previous data and emit only sanitized error categories.
Only one polling worker may hold the installation's database lock.

Containers run as UID/GID `10001`, with a read-only root filesystem, dropped
capabilities, no privilege escalation, and a small temporary filesystem. The database
volume remains writable. On an existing volume or host bind mount, arrange ownership
for UID/GID `10001` before upgrading; do not make the database world-writable.
Back up first. Do not delete the volume or use `docker compose down -v` during upgrades.

The image health check uses `/ready`; `/health` remains available without storage.
`/ready` returns `503` for inaccessible or unmigrated storage, not for missing live
GitHub connectivity. Check `docker compose logs worker` for collection status. Stop
the worker before using `docker compose exec copilot-stats python -m scripts.sync_once`
manually; restart it afterward. Do not run parallel manual collectors. The worker is a
Linux/POSIX entry point; other deployments can schedule the one-shot CLI themselves.

## HTTPS and privacy

The published port is bound to `127.0.0.1:8000`, not the public network. Terminate TLS
at a reverse proxy and forward to that loopback address. Do not expose port 8000
directly. Restrict ingress, enforce request/body/read timeouts and a body limit matching
the receiver's `max_payload_bytes`, and apply gateway rate limits. Set HSTS at the
HTTPS proxy only, after verifying your domain and TLS configuration. Uvicorn does not
trust forwarded headers by default; the application does not depend on them.

Public cards intentionally expose the configured user's aggregates. Disable public
JSON using `api.public_json.enabled: false` when appropriate, or restrict routes at
the proxy for a private installation. SVG/JSON responses, including errors, have
content-type, referrer, and restrictive content-security headers. API documentation
routes and Uvicorn access logs are disabled. Configure the proxy not to log tokens,
authorization headers, request bodies, sensitive URL parameters, or full source reports.

OTLP always requires a bearer credential, bounds compressed and decompressed bodies,
and validates timestamps and allowlisted attributes before an atomic write. Content
capture and unauthenticated ingestion cannot be enabled. Never put prompts, responses,
code, or credentials in allowed model/client/device labels. Rate limits are per process;
keep one web process unless an external gateway enforces installation-wide limits.

## Credential rotation

Keep `.env` private (for example, mode `600`) and out of version control and backups of
public configuration. Use least-privilege GitHub tokens and a high-entropy ingest token.
Generate a replacement, update the secret environment, recreate affected processes,
then revoke the old GitHub token. For OTel, update all devices and recreate the web
service; the previous bearer token stops working immediately. Restarting alone does not
reload a changed Compose environment file: use `docker compose up -d --force-recreate`
(with `--profile polling` for polling deployments). No credentials are accepted in URLs.

## Backup and restore

Create a consistent SQLite backup using the online backup API; do not copy a live
database file without its WAL. The command never overwrites an existing destination
and checks backup integrity. Export it outside the container volume and restrict access:

```bash
docker compose exec copilot-stats python -m scripts.backup_database /app/data/backup.db
docker compose cp copilot-stats:/app/data/backup.db ./copilot-stats-backup.db
chmod 600 copilot-stats-backup.db
```

Move the exported backup to protected storage and remove the temporary volume copy
after verifying it. Use a new filename for the next backup. Backups contain private
retained usage and device labels, but no source credentials.

To restore, stop both web and worker, preserve the current database and any `-wal` /
`-shm` files as a recovery copy, then replace the database in the named volume with the
checked backup. Remove only the old database's WAL/SHM files while all writers are
stopped; do not attach old WAL files to the restored database. Ensure ownership remains
`10001:10001`. Run `docker compose run --rm migrate` and restart the deployment.
Verify `/ready` and a card before resuming device exports or manual collection.

For data deletion, stop ingestion and all writers, back up if required, then remove only
this installation's database/WAL/SHM files and its private backups. Re-run migrations
before restarting. OTel cannot recover events predating ingestion; polling recovery is
bounded by GitHub's report history. Provider changes preserve old history rather than
deleting it automatically.
