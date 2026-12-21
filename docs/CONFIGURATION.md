# Configuration

[All user guides](README.md) · [Deployment](DEPLOYMENT.md)

## Provider precedence

`DATA_PROVIDER` in the environment overrides `data_source.provider` in YAML. A deployment must still select exactly one provider.

Personal billing and organization/enterprise collection, live cards, and JSON statistics are available. OTLP JSON ingestion supports a limited allowlisted delta-metric contract, not a verified direct VS Code exporter integration. See [Provider compatibility](API_COMPATIBILITY.md).

The public YAML file is for non-secret behavior. Secrets remain in environment variables:

- `GITHUB_TOKEN` for personal billing or organization/enterprise access
- `OTEL_INGEST_TOKEN` for OpenTelemetry ingestion
- `APP_SECRET_KEY` for application security

## Provider requirements

| Provider | Required environment |
|---|---|
| `personal_billing` | `GITHUB_USERNAME`, `GITHUB_TOKEN`, `DATA_PROVIDER=personal_billing` |
| `organisation` | `GITHUB_USERNAME`, `GITHUB_TOKEN`, and exactly one of `GITHUB_ORGANISATION` or `GITHUB_ENTERPRISE` |
| `opentelemetry` | `GITHUB_USERNAME`, `OTEL_INGEST_TOKEN`, `DATA_PROVIDER=opentelemetry` |

## Files

For Vercel, enter secrets as dashboard environment variables and paste the complete
YAML document into optional `PUBLIC_CONFIG_YAML`. It overrides the local file. The
hosted build validates it and migrates Neon PostgreSQL; no secret file needs to be
committed. `DATA_PROVIDER` and `GITHUB_USERNAME` still select the effective provider
and account. `CRON_SECRET` protects the internal scheduled route. See [Deployment](DEPLOYMENT.md).

- [.env.example](../.env.example) contains deployment placeholders.
- [config/config.example.yml](../config/config.example.yml) contains the complete public schema.
- Unknown YAML keys are rejected.

Vercel validates settings during the build. For a configured local installation,
you can also validate the public configuration and environment:

```bash
.venv/bin/python scripts/validate_config.py
```

## Personal billing collection

`data_source.personal_billing` controls non-secret collection settings:

| Setting | Default | Meaning |
|---|---|---|
| `sync_interval` | `6h` | Minimum interval between attempts. Accepts positive integers followed by `m`, `h`, or `d`, from one hour through 365 days. |
| `include_ai_credits` | `true` | Collect the AI-credit usage report and any available token categories. |
| `include_premium_requests` | `true` | Collect the separate premium-request report. |
| `include_total_usage` | `false` | Opt into the enhanced-billing total usage endpoint; retain Copilot products only. |
| `backfill_months` | `24` | Collect between 1 and 24 monthly periods, including the current month. |

At least one report must be enabled. Successful historical months are refreshed after seven days; the current month is fetched on every due invocation. Failed months do not advance their checkpoints. Collection does not manufacture daily records from monthly totals.

Vercel automatically migrates storage during the build and collects through its
authenticated cron. Do not run the local commands below as additional Vercel setup.
For a local Python installation, apply the schema and invoke the collector from the project root:

```bash
alembic upgrade head
python -m scripts.sync_once
```

`python -m scripts.sync_once --force` bypasses the installation's attempt interval, not the seven-day historical refresh policy. Schedule the CLI yourself, or run the separate Linux/POSIX `python -m scripts.worker` process. Compose enables that worker with `--profile polling`; the web process never starts it. The CLI exits with `0` on success or an early skip, `2` for a partial result, and `1` on failure.

For Docker Compose, the image includes the migration configuration and collector:

```bash
docker compose run --rm migrate
docker compose exec copilot-stats python -m scripts.sync_once
```

Compose runs migrations automatically before service startup. Stop the polling worker
before manual collection and restart it afterward. See [Deployment](DEPLOYMENT.md) for
worker profiles, durable storage, HTTPS, credential rotation, and backup/restore.

OpenTelemetry requires authentication and forbids content capture regardless of provider
selection: `content_capture: true` or `require_authentication: false` is rejected during
configuration validation. The polling worker is not used for event ingestion.

Collection validates `GITHUB_USERNAME` through `/user` and validates user-bearing billing reports case-insensitively. Existing provider history is retained, but changing the billing username in a populated installation is rejected. Use a separate database or an explicit backed-up reset rather than mixing account history.

Gross, discounted, and net amounts and quantities are separate. Premium-request and total-usage metrics have their own keys and must not be added to AI-credit report totals. Amounts use `source_amount`, since the verified report schema does not specify a currency. Missing fields are omitted, including grouped totals with missing contributors; verified zeros remain zero. Successful refreshes replace obsolete fields, while failed reports retain their previous observations.

## History selection and filters

`stats.history.period` selects the aggregation window: `7`, `14`, `28`, `30`, `90`, `180`, `365`, or `all`. Selection is aligned to the provider's reporting granularity rather than inventing finer data: monthly sources use complete monthly reports, daily sources include the requested days plus the current day, and event-only OpenTelemetry sources use an exact lookback window. `all` retains everything stored locally within provider history limits. Periods are selection windows; monthly reports are never split, prorated, or converted into daily points.

`stats.history.filters` applies include allowlists and exclude denylists at aggregation time. Supported dimensions include `model`, `sku`, `product`, `language`, `feature`, `ide`, `client`, `tool`, `agent`, `unit_type`, and `report_type`. Filters do not mutate stored observations. A missing dimension fails an include rule and passes an exclude rule. Include and exclude rules combine with AND, and filtering happens on current revisions before totals and chart series are calculated.

```yaml
stats:
  history:
    period: 90
    filters:
      include:
        - dimension: model
          values: [GPT-5]
      exclude:
        - dimension: language
          values: [plaintext]
```

## Card presentation

The card renderer supports `card.theme` values `dark`, `light`, and `midnight`,
and `card.layout` values `compact`, `default`, and `full`. Compact cards focus on summary
tiles and history; default cards add up to
five model/language entries, while full cards include up to ten entries and exact
metric and collection metadata. Additional entries are explicitly marked omitted.

`card.title` and `card.footer` optionally replace the visible heading and footer.
`card.show_updated_at` controls the default collection timestamp footer. A custom
footer replaces that default. `card.number_format` is `exact` (grouped decimal values)
or `compact` (abbreviated summary values), or `rounded` (two decimal places for summary,
billing, and model/language values, with half-even rounding). For example:

```yaml
card:
  number_format: rounded
```

Rounding changes presentation only, not stored observations or JSON statistics.
Accessibility descriptions, full-layout exact details, and chart
tooltips retain exact values.

`card.sections` controls `models`, `languages`, `billing`, `token_usage`, and
`agent_activity`. Hidden metrics are also removed from accessibility descriptions.
These settings never enable unsupported metrics or change stored data. Model and
language bars compare one provider-specific metric and unit at a time; they are not
percentages of all usage. Missing or incomplete metrics are omitted, not shown as zero.

## Public routes and caching

`/config` returns the effective validated public configuration, including defaults
and the username/provider selected by environment variables. Its top-level sections
are `app`, `data_source`, `stats`, `card`, and `api`. Organization/enterprise targets
and download-host allowlists are omitted, as are all environment secrets, database
URLs, and raw YAML. Keep custom titles, footers, and filters non-secret: they are
public configuration. The endpoint does not access storage or start collection,
uses `Cache-Control: no-store`, and remains available when statistics JSON is disabled.
Configuration changes still require a restart or Vercel redeployment.

`/{username}` and `/{username}.svg` serve the same self-contained SVG. `/api/{username}`
returns selected normalized metrics, chart series, capabilities, and collection metadata;
Decimal values are JSON strings to retain precision. Other usernames return `404`.
`api.public_json.enabled: false` disables JSON while retaining cards. Card section
visibility controls SVG, not the JSON aggregates; disable JSON when those aggregates
should not be public. Neither route performs a GitHub fetch or starts synchronization.

For SQLite, `api.cache_ttl_seconds` bounds the in-process SVG/JSON cache lifetime; zero disables reuse.
Committed SQLite writes, including CLI collectors and other web workers, invalidate the
cache on the next request. Configuration changes require a service restart. Responses
include ETags and support `If-None-Match`; HTTP caches must revalidate. Data is marked
stale after twice the selected provider's configured collection interval.

PostgreSQL reads fresh committed history on every request rather than using SQLite's
`PRAGMA data_version` cache. Vercel schedules authenticated collection at
`/api/internal/sync`; missing/incorrect `CRON_SECRET` returns `401`. Collection requires
PostgreSQL, bounds runtime, and prevents overlapping cron runs using a transaction-scoped
advisory lock. Cards never call it. The daily Hobby schedule is separate from the
provider's configured minimum attempt interval; use `24h` for daily polling deployments.

`/health` checks the process. `/ready` verifies the actual database schema and returns
`503` until storage is accessible and migrated. It reports sanitized collection metadata,
not token validity or live GitHub availability. Vercel's build and Docker's migration
service prepare storage; local Python installations run `alembic upgrade head` explicitly.
The web service never creates tables or applies migrations automatically. Use the local
`python -m scripts.sync_once` CLI for administration; there is no public sync endpoint.

## Limited OTLP JSON ingestion

Select `DATA_PROVIDER=opentelemetry`, set a high-entropy `OTEL_INGEST_TOKEN`, and set
`data_source.opentelemetry.enabled: true`. The receiver always requires
`Authorization: Bearer <token>` and HTTPS should be provided by your deployment.
Send `application/json` to `/metrics/otlp/v1/metrics`. Uncompressed and gzip bodies
are supported. `max_payload_bytes` defaults to 1 MiB before and after decompression;
`requests_per_minute` defaults to 60 per process for authenticated requests. Rate-limited
responses return `429` with `Retry-After`. These limits are not a distributed gateway.

The body must use OTLP `resourceMetrics` / `scopeMetrics` / `metrics` with `sum`, integer
`aggregationTemporality: 1` (delta), and `dataPoints` with `timeUnixNano` and one of
`asInt` or `asDouble`. Supported names/units are:

| Metric name | Unit |
|---|---|
| `otel.model_requests` | `requests` |
| `otel.tokens.input` | `tokens` |
| `otel.tokens.output` | `tokens` |
| `otel.chat_messages` | `count` |
| `otel.agent_sessions` | `count` |

Only `model`, `ide`, `client`, `agent`, and `source_scope` string point attributes are
retained. Optional resource `service.instance.id` identifies a device and must contain
1-128 letters, digits, dots, underscores, or hyphens. Other attributes and content are
discarded. Do not place sensitive content in allowlisted labels. Future timestamps are
bounded by `accepted_clock_skew_seconds`; `retention_days`, when nonzero, rejects older
events. Invalid/unsupported batches are rejected atomically with `400`; storage failures
return `503`. Successful requests return `200` and `{}` only after a durable transaction.
Repeated point identities are upserted, including retries across service restarts.

This is a limited metrics receiver, not a verified VS Code/Copilot integration. Native
exporters may emit different metric names, attributes, traces, or logs; those formats
are not silently converted. Cumulative sums, gauges, histograms, and binary protobuf
are rejected. Collection is forward-only, with no historical GitHub backfill. Credentials
are per instance; rotate the environment secret and restart to revoke the old token.
