# Deployment

[All user guides](README.md) · [Choose a provider](providers/README.md)

## Recommended: Vercel + Neon (hosted, free tiers)

This runs the API and embeddable SVG on Vercel, stores history in Neon PostgreSQL,
and uses an authenticated Vercel cron job for collection. No personal computer or
continuously running worker is required. SQLite/Docker remains an alternative below.

Before starting, have a GitHub fork, Vercel and Neon accounts, and the credentials
from your [provider's setup guide](providers/README.md). No local Python or Docker
installation is needed. Keep secrets private throughout setup.

Vercel Hobby and Neon Free have usage quotas. Keep both on their free plans and monitor
usage; free hosting is not unlimited or an SLA. See [Vercel Hobby](https://vercel.com/docs/plans/hobby)
and [Neon plans](https://neon.com/docs/introduction/plans).

### 1. Put the application in your GitHub fork

Fork this repository, or push these changes to your existing fork through your normal
Git workflow. Never commit `.env`, real database URLs, or private configuration files.
Vercel deploys the committed repository, not uncommitted files on your computer.

### 2. Create a free Neon database

1. Sign in to [Neon](https://console.neon.tech/) and create a project on **Free**.
2. Choose a region near your intended Vercel region.
3. Open **Connect**, select the database/role, and **disable connection pooling**.
4. Copy the PostgreSQL connection string, including its password and TLS parameters.
   It usually starts with `postgresql://` and includes `sslmode=require`.

That complete string becomes `DATABASE_URL` in Vercel. Do not use the local
`sqlite:///...` value from `.env.example`. Keep this URL private. A separate database
or Neon branch should be used for preview/testing deployments.

Use the direct hostname (without `-pooler`) for this deployment. The build runs
schema migrations using the same `DATABASE_URL` as the application; Neon recommends
[direct connections for migrations](https://neon.com/docs/connect/connection-pooling).

### 3. Import your fork into Vercel and enter secrets

In [Vercel New Project](https://vercel.com/new), import your fork. Keep the repository
root as **Root Directory** and use the detected **FastAPI** framework. The committed
`vercel.json` supplies the build command, function settings, and daily cron job.
You do not need to run Docker or Uvicorn yourself.

Before clicking **Deploy**, add these **Production environment variables**:

| Variable | Value |
|---|---|
| `DATA_PROVIDER` | `personal_billing`, `organisation`, or `opentelemetry` |
| `GITHUB_USERNAME` | Your actual GitHub username |
| `DATABASE_URL` | The complete direct Neon connection string, with pooling off |
| `CRON_SECRET` | A new random secret of at least 16 characters; required for all Vercel modes |
| `GITHUB_TOKEN` | Your GitHub token for billing or managed reports; not required for OTel |
| `GITHUB_ORGANISATION` or `GITHUB_ENTERPRISE` | Exactly one target, only for managed reports |
| `OTEL_INGEST_TOKEN` | A separate ingest secret, only for OTel |

Generate a secret locally with `openssl rand -hex 32`, then paste the output into
the appropriate Vercel field. Use different secrets for cron and OTel. Never put them
in an embed URL. Provider permissions are explained in the [provider guides](providers/).

You can copy values from your private `.env` into the dashboard (or import `.env` if
the dashboard offers that action), but **override `DATABASE_URL` with Neon** and add
`CRON_SECRET`. Vercel uses dashboard variables; the actual `.env` is excluded from
deployment uploads and function bundles. Do not enable production credentials for
untrusted pull-request previews.

### 4. Copy your YAML settings into Vercel

Add an optional multiline environment variable named **`PUBLIC_CONFIG_YAML`**. Paste
the complete contents of your local `config/config.yml` into its value. It takes
precedence over the local YAML file and is validated against the same schema.
The private local file is not uploaded or committed. There is no special `.config`
file: the supported configuration is `config/config.yml` or `PUBLIC_CONFIG_YAML`.

Use the complete YAML example in your selected provider guide:
[personal billing](providers/PERSONAL_BILLING.md#3-prepare-the-public-configuration),
[organization/enterprise](providers/ORGANISATION.md#3-prepare-the-public-configuration),
or [OpenTelemetry](providers/OPENTELEMETRY.md#4-prepare-the-public-configuration).
For an easy first personal-billing deployment, this is sufficient:

```yaml
app:
  username: YOUR_GITHUB_USERNAME
data_source:
  provider: personal_billing
  personal_billing:
    sync_interval: 24h
    backfill_months: 1
card:
  theme: dark
  layout: default
  number_format: rounded
```

Replace the username. After verifying collection, increase `backfill_months` up to
24 if desired. Start small to keep initial collection within the function time limit.
Existing retained history is not deleted when changing this setting. OTel deployments
must instead select `opentelemetry` and set `data_source.opentelemetry.enabled: true`.
Keep prompts/response capture disabled. Secrets belong in their own environment fields,
not the YAML. See [Configuration](CONFIGURATION.md) for all supported settings.

### 5. Deploy, check readiness, and collect

Click **Deploy**. The build validates configuration and runs Alembic migrations against
Neon before deployment. It does not fetch GitHub reports during the build. Missing or
invalid settings fail explicitly; the build never substitutes temporary SQLite storage.

Open `https://YOUR-PROJECT.vercel.app/ready` and confirm a `200` ready response.
Open `https://YOUR-PROJECT.vercel.app/config` to inspect effective public settings,
including defaults and the environment-selected username/provider. It excludes secrets,
database URLs, organization/enterprise targets, and download-host allowlists.
Open `https://YOUR-PROJECT.vercel.app/YOUR_GITHUB_USERNAME.svg` to see the card.
An empty card before the first collection is normal. If `/ready` reports both
`collection.last_attempt_at` and `collection.last_success_at` as `null`, no collection
attempt has been recorded; loading YAML and deploying do not collect GitHub reports.

The committed cron calls `/api/internal/sync` once daily, at `0 0 * * *` UTC.
On Hobby, invocation timing can be imprecise; the deployment must be in Production.
For the first billing/managed collection, select the project in Vercel, then open
**Observability** in the sidebar, **Schedules**, and the **Cron Jobs** tab.
See [Managing Cron Jobs](https://vercel.com/docs/schedules/cron-jobs/manage-cron-jobs).
Use the job's manual run action, then reload `/ready` and the card.
Vercel sends `CRON_SECRET` as a bearer header. Opening this route in a browser without that
header correctly returns `401`; never add the secret to a query string.

If the dashboard has no manual run action, invoke the same endpoint from a trusted
terminal. This Bash example prompts for the secret without saving its value in shell
history; do not run it with shell tracing enabled or share the secret:

```bash
read -r -s -p 'Vercel CRON_SECRET: ' cron_secret
printf '\n'
printf 'Authorization: Bearer %s\n' "$cron_secret" |
  curl --fail-with-body --max-time 300 --header @- \
    https://YOUR-PROJECT.vercel.app/api/internal/sync
unset cron_secret
```

Run this against your production domain over HTTPS. A `completed` response indicates
success; `partial` or `failed` requires checking invocation logs and `/ready`'s
`collection.last_error_code`. Repeated calls still respect the provider's minimum
attempt interval. A `401` means the secret did not match the deployed environment.

Collection is bounded to 240 seconds within a 300-second function. Overlapping runs
return `409`; source failures/partial results return an error status while preserving
previously committed history. A timeout can require a smaller backfill and another run.
Public SVG/JSON requests only read the database; they never trigger GitHub polling.
OTel mode receives metrics by HTTP and its cron returns `event_driven` without polling.
Native VS Code exporter compatibility remains limited as explained in the OTel guide.

### 6. Embed your public Vercel URL

Ensure your **Production deployment is publicly accessible**, not behind Vercel login
or Deployment Protection. GitHub's image proxy must be able to fetch it anonymously.
Keep previews protected as needed; never expose administrative credentials.

```markdown
![GitHub Copilot Stats](https://YOUR-PROJECT.vercel.app/YOUR_GITHUB_USERNAME.svg)
```

Paste that into your GitHub profile README. Use the stable production domain, not an
individual preview URL. GitHub may cache images, so display updates may lag collection.

## Troubleshooting

| Symptom | What to check |
|---|---|
| Build fails with `database_error` | Use Neon's direct URL with pooling off, retain TLS parameters, and redeploy. A compute waking in Neon does not prove migrations succeeded. |
| Empty card; `last_attempt_at` is `null` | No recorded collection attempt. Run the billing/managed cron, or send compatible telemetry. Deploying and opening the SVG do not collect data. |
| Cannot find cron jobs | Open the project, then **Observability → Schedules → Cron Jobs**, not Settings. Ensure the deployment is Production and cron jobs are enabled. |
| Manual collection returns `401` | Use the deployed `CRON_SECRET` as a bearer header. A browser request without it is unauthorized. Environment changes require redeployment. |
| Collection returns `409` | Another collector holds the lock; wait before retrying. |
| Timeout or stale data | Check invocation logs, use a smaller backfill, and remember immediate retries respect `sync_interval`. |
| Settings do not match your YAML | Inspect `/config`, verify `PUBLIC_CONFIG_YAML` and environment overrides, then redeploy. |
| GitHub profile shows an old card | Compare the production SVG directly; GitHub's image proxy can cache it. |

**Partial cards:** `PARTIAL DATA` means successful reports were committed but at
least one enabled report/month failed. `last_success_at` remains `null` until an
entire run succeeds, even when values already appear. `invalid_payload` can mean
an unparseable/invalid response or an unexpected HTTP status; it does not invalidate
successfully retained reports. Billing invocation logs identify the failed report type
and month without exposing tokens or report contents. Diagnose that scope rather than
guessing from the card. `/ready` confirms storage readiness, not complete collection.

## Updating, rotation, and backups

- Push code changes to redeploy. Editing dashboard variables or `PUBLIC_CONFIG_YAML`
  requires a redeployment before the server sees them.
- Keep Production and Preview database/credential scopes separate. Preview migrations
  must not modify the production database.
- Rotate secrets in Vercel and sending clients, redeploy, then revoke old GitHub tokens.
- PostgreSQL responses read fresh committed data without SQLite's process-local cache.
  OTel rate limits remain per process; use gateway limits if global enforcement is needed.
- Use Neon's export/restore tools or PostgreSQL backups for hosted history. The SQLite
  backup CLI below is **not** for Neon. Check Free plan restore limits and keep your own
  protected export if long-term recovery matters.

## Alternative: Docker Compose on a server or locally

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

## Docker HTTPS and shared privacy guidance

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

## Docker credential rotation

Keep `.env` private (for example, mode `600`) and out of version control and backups of
public configuration. Use least-privilege GitHub tokens and a high-entropy ingest token.
Generate a replacement, update the secret environment, recreate affected processes,
then revoke the old GitHub token. For OTel, update all devices and recreate the web
service; the previous bearer token stops working immediately. Restarting alone does not
reload a changed Compose environment file: use `docker compose up -d --force-recreate`
(with `--profile polling` for polling deployments). No credentials are accepted in URLs.

## SQLite/Docker backup and restore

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
