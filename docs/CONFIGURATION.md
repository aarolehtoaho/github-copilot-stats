# Configuration

## Provider precedence

`DATA_PROVIDER` in the environment overrides `data_source.provider` in YAML. A deployment must still select exactly one provider.

Personal billing collection is available in the current release. Organization/enterprise collection, OpenTelemetry ingestion, and card presentation are not yet available; configuring their options does not enable them. See [Provider compatibility](API_COMPATIBILITY.md).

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

- [.env.example](../.env.example) contains deployment placeholders.
- [config/config.example.yml](../config/config.example.yml) contains the complete public schema.
- Unknown YAML keys are rejected.

Validate the public configuration and environment:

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

Apply the schema, then invoke the manual collector from the project root:

```bash
alembic upgrade head
python -m scripts.sync_once
```

`python -m scripts.sync_once --force` bypasses the installation's attempt interval, not the seven-day historical refresh policy. Schedule repeated CLI invocations using your deployment's scheduler. The web application does not yet start an automatic collection worker. The CLI exits with `0` on success or an early skip, `2` for a partial result, and `1` on failure.

For Docker Compose, the image includes the migration configuration and collector:

```bash
docker compose exec copilot-stats alembic upgrade head
docker compose exec copilot-stats python -m scripts.sync_once
```

The token must identify the configured `GITHUB_USERNAME`; collection validates this through `/user` and validates user-bearing billing reports case-insensitively. Existing provider history is retained, but changing the billing username in a populated installation is rejected. Use a separate database or an explicit backed-up reset rather than mixing account history.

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

The offline card renderer supports `card.theme` values `dark`, `light`, and `midnight`,
and `card.layout` values `compact`, `default`, and `full`. Live SVG routes are not yet
available. Compact cards focus on summary tiles and history; default cards add up to
five model/language entries, while full cards include up to ten entries and exact
metric and collection metadata. Additional entries are explicitly marked omitted.

`card.title` and `card.footer` optionally replace the visible heading and footer.
`card.show_updated_at` controls the default collection timestamp footer. A custom
footer replaces that default. `card.number_format` is `exact` (grouped decimal values)
or `compact` (abbreviated summary values); accessibility descriptions and chart
tooltips retain exact values.

`card.sections` controls `models`, `languages`, `billing`, `token_usage`, and
`agent_activity`. Hidden metrics are also removed from accessibility descriptions.
These settings never enable unsupported metrics or change stored data. Model and
language bars compare one provider-specific metric and unit at a time; they are not
percentages of all usage. Missing or incomplete metrics are omitted, not shown as zero.
