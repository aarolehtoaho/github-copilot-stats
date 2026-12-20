# Copilot Stats

A self-hosted GitHub Copilot statistics card for your GitHub profile README.

Copilot Stats is designed around three independent data sources, each with its own authentication, available metrics, and update schedule. Choose one data source rather than combining reports with different meanings.

The application supports personal billing and organization/enterprise collection, local storage, live SVG cards, and a public statistics API. An authenticated OTLP/HTTP JSON receiver accepts the documented allowlisted delta metrics; direct VS Code exporter compatibility remains unverified. See [Provider compatibility](docs/API_COMPATIBILITY.md) before setup.

## Choose a data provider

Setup guides: [personal billing](docs/providers/PERSONAL_BILLING.md),
[organization/enterprise](docs/providers/ORGANISATION.md), and
[limited OpenTelemetry receiver](docs/providers/OPENTELEMETRY.md).

### 1. Personal Billing API (recommended for personal accounts)

For individual GitHub accounts, including eligible Copilot Pro / Student accounts, use GitHub's personal billing usage endpoints.

Potential metrics depend on the response returned by GitHub:

- AI credit usage and billable quantities.
- Model names and model-level usage.
- Input and output tokens.
- Image input and output tokens, when returned.
- Cache read and cache write tokens.
- Gross, discounted, and net quantities and amounts.
- Monthly usage history available through the endpoint.

This provider is the default recommendation for personal accounts. GitHub may return zero net cost when usage is fully discounted by a subscription or benefit. Gross usage and net billed amount are different measurements and must be displayed separately.

Personal billing endpoints:

- `GET /users/{username}/settings/billing/ai_credit/usage`
- `GET /users/{username}/settings/billing/premium_request/usage`
- `GET /users/{username}/settings/billing/usage`

Personal billing uses GitHub REST API version `2026-03-10` and requires the fine-grained user permission `Plan: read`. Account eligibility and available fields vary by Copilot subscription or benefit. See [Provider compatibility](docs/API_COMPATIBILITY.md) for requirements and limitations.

### 2. Organisation / Enterprise Copilot Usage Metrics API

For eligible organizations and enterprises with Copilot usage metrics enabled and the required role/token permissions.

Depending on report type and API coverage, available metrics can include:

- Per-user daily and rolling 28-day usage.
- User-initiated interactions and code-generation activity.
- Code acceptance activity and lines-of-code metrics.
- Language, model, feature, IDE, client, CLI, and agent breakdowns.
- Custom agent, MCP, plugin, skill, and slash-command usage where included in the report schema.
- Pull request metrics where included in the report schema.

Organization and enterprise reports are separate from personal billing reports. They are often delivered as NDJSON files through short-lived download URLs. The application must download those files promptly, parse them line by line, and filter records to the configured GitHub user before persistence.

This provider is not required for personal accounts. Do not tell personal Copilot Pro users to create an organization just to use Copilot Stats.

### 3. VS Code OpenTelemetry

For users who use GitHub Copilot in a compatible VS Code environment and want event-level Chat/Agent telemetry.

Depending on the VS Code version, Copilot extension, active harness, and emitted event attributes, available metrics can include:

- Chat and Agent model requests.
- Input, output, and cached token counts when emitted.
- Model names.
- Agent sessions and turns.
- Tool calls and their duration.
- Agent edit/change events.
- Added and removed lines where emitted.

OpenTelemetry is a forward-looking event stream. It does not retrieve historical Copilot activity from before telemetry was enabled. Each VS Code installation or profile that should contribute data needs its own exporter configuration. Settings and available events depend on the VS Code runtime and Copilot extension version.

OpenTelemetry does not guarantee visibility into every ordinary inline completion acceptance. Do not claim full inline-completion analytics unless the active VS Code/Copilot telemetry contract explicitly provides those events.

## Provider comparison

| Provider | Best suited for | Collection model | Historical data |
|---|---|---|---|
| Personal Billing API | Personal GitHub accounts | Scheduled API polling | Whatever history GitHub exposes through billing endpoints |
| Organisation / Enterprise API | Eligible managed accounts | Scheduled API polling and report downloads | Bounded by GitHub's report availability |
| OpenTelemetry | VS Code Chat/Agent activity | Events exported during use | Starts when telemetry collection is enabled |

Only one provider is active per installation. The providers share an application interface, not a common set of guaranteed metrics. The card displays only metrics supported by the selected provider and present in the collected data. An unavailable metric is omitted or explicitly marked unavailable, never shown as zero by assumption.

## Features

- Self-hosted personal billing collection without a central SaaS account.
- Separate AI-credit, premium-request, and optional Copilot total-usage reports.
- Local monthly history with precise amounts and separate token categories.
- Configurable report selection, backfill, and collection intervals.
- Configurable history windows (including all retained data) and dimension filters that do not alter stored observations.
- Separate polling worker or manual collection invoked by your scheduler.
- Hosted Vercel deployment with Neon PostgreSQL, secret/configuration dashboard values, and scheduled collection.
- Optional non-root Docker Compose deployment with automatic migrations and persistent SQLite storage.
- Health and readiness endpoints.

## Preview / embed

This personal billing preview uses synthetic demo data, not a real account:

![Personal billing demo card](docs/demo/personal-billing.svg)

After migrating the database and collecting data, use either live SVG route:

```markdown
![GitHub Copilot Stats](https://YOUR-INSTANCE.example.com/YOUR_GITHUB_USERNAME)
```

Or use the explicit SVG route:

```markdown
![GitHub Copilot Stats](https://YOUR-INSTANCE.example.com/YOUR_GITHUB_USERNAME.svg)
```

The card is generated from the selected provider's capabilities. Different providers can therefore produce different card sections while retaining a consistent visual style.

## Quick start

### 1. Fork and clone

1. Fork this repository to your GitHub account.
2. Clone your fork:

   ```bash
   git clone https://github.com/YOUR_GITHUB_USERNAME/github-copilot-stats.git
   cd github-copilot-stats
   ```

3. Copy the environment template:

   ```bash
   cp .env.example .env
   ```

### 2. Select one provider

Set `DATA_PROVIDER` in `.env` or in the deployment environment. Supported values:

- `personal_billing`
- `organisation`
- `opentelemetry`

Example for a personal account:

```dotenv
DATA_PROVIDER=personal_billing
GITHUB_USERNAME=your-github-username
GITHUB_TOKEN=github_pat_REPLACE_ME
```

Create a fine-grained personal access token with the minimum documented permission required by the personal billing endpoint, currently `Plan: read`. Set the token's resource owner to your own account where GitHub requires it. Confirm the current endpoint-specific permission requirements in GitHub's documentation before deployment.

The `organisation` option collects managed-account reports for eligible organizations or enterprises. See [Provider compatibility](docs/API_COMPATIBILITY.md) for eligibility requirements.

The `opentelemetry` option provides authenticated OTLP/HTTP JSON ingestion of allowlisted delta metrics. It is not a verified direct VS Code exporter integration. See [Configuration](docs/CONFIGURATION.md) for the accepted format and limitations.

Do not enable multiple providers in one installation. Provider selection is explicit and validated at startup.

### 3. Configure collection

Copy the public configuration template if needed:

```bash
cp config/config.example.yml config/config.yml
```

Configure report selection, the number of months to backfill, and the collection interval under `data_source.personal_billing`. Secrets belong in environment variables, never in the public YAML file. See [Configuration](docs/CONFIGURATION.md) for supported settings.

### 4. Deploy

Use **Vercel Hobby + Neon Free** for a hosted API and embeddable HTTPS card without
running anything on your personal computer. Import your fork into Vercel, set provider
secrets and the Neon `DATABASE_URL` in its dashboard, and paste YAML into
`PUBLIC_CONFIG_YAML`. Builds migrate the database; authenticated daily cron collects
billing/managed reports. Both free tiers have usage limits.

Follow the [step-by-step hosted deployment guide](docs/DEPLOYMENT.md). It also keeps
the Docker/SQLite instructions as an alternative. Never commit `.env` or a database URL.
Native OTel exporter limitations still apply to hosted deployments.

### 5. Embed the card

Card embedding reads retained database history. Before collecting data, the card shows an empty state.

Add this to the profile README repository named after your GitHub username:

```markdown
![GitHub Copilot Stats](https://YOUR-PROJECT.vercel.app/YOUR_GITHUB_USERNAME.svg)
```

## Configuration overview

The public YAML config controls non-secret collection behavior. Environment variables control secrets and deployment-specific values.

Example:

```yaml
app:
  username: your-github-username

data_source:
  provider: personal_billing
  personal_billing:
    sync_interval: 6h
    backfill_months: 24
    include_ai_credits: true
    include_premium_requests: true
    include_total_usage: false
```

See `config/config.example.yml` for presentation options and [Configuration](docs/CONFIGURATION.md) for collection, history, section visibility, and caching settings.

## Routes

Public routes serve only the configured username, matched case-insensitively. Rendering does not contact GitHub.

| Route | Description |
|---|---|
| `/health` | Health status without secrets |
| `/ready` | Selected provider, actual database readiness, and sanitized collection status |
| `/{username}` or `/{username}.svg` | Capability-driven SVG over retained history |
| `/api/{username}` | Exact normalized metrics, history, capabilities, and freshness; can be disabled |
| `POST /metrics/otlp/v1/metrics` | Authenticated allowlisted OTLP JSON delta metrics, only when OTel ingestion is enabled |
| `GET /api/internal/sync` | Administrative scheduled collection; requires `CRON_SECRET`, uses PostgreSQL, never called by card requests |

The initial product is a single-user self-hosted instance. It is not a public multi-tenant SaaS. The configured username must match the identity validated by the selected provider where the provider supports identity verification.

## Data, privacy, and security

- Keep GitHub tokens in environment variables or secret storage. Never commit `.env` or share credentials in public URLs.
- The personal billing collector checks the configured account and stores normalized metrics, not raw reports or repository names.
- The instance is for one configured user. Do not reuse a populated billing database for another account.
- Public cards expose configured aggregate sections; the JSON route exposes selected normalized aggregates. Disable `api.public_json.enabled` if those aggregates should not be public.
- Use HTTPS and rotate credentials if exposed.
- Persist the database volume and back it up if history matters.
- OTel authentication is mandatory; prompt, response, and code capture cannot be enabled.

## Important metric semantics

- Gross usage, discounts, net quantity, and net billed amount are distinct. A zero net amount does not mean zero usage.
- Token input, output, image, cache-read, and cache-write counts must remain separate.
- Billing reports may aggregate usage by model and month. Do not infer request counts from token totals.
- Organisation reports and personal billing reports have different semantics. Do not combine their totals as if they were equivalent.
- OpenTelemetry event counts are not necessarily equivalent to GitHub billing request counts.
- Missing, unsupported, null, and zero values must remain distinct.
- History is limited to data available from the selected source and successfully collected and retained by your instance.

## Local run

Optional credential-backed checks run only locally:

```bash
pip install -e ".[dev]"
python -m pytest tests/live --run-live -rs
```

These checks read local `.env` values (environment variables override them), report
missing/placeholders as skips, and never run in CI or without `--run-live`. Billing
and managed-report checks make bounded read-only GitHub requests without writing your
database. The OTel check validates the configured key against an isolated local receiver;
it does not certify native VS Code exporter compatibility. See the
[OTel setup guide](docs/providers/OPENTELEMETRY.md) for key generation and runtime settings.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .
alembic upgrade head
python -m scripts.sync_once
uvicorn app.main:app
```

## Official documentation

- [GitHub REST API: Billing](https://docs.github.com/en/rest/billing/usage)
- [GitHub REST API: Copilot Usage Metrics](https://docs.github.com/en/rest/copilot/copilot-usage-metrics)
- [Copilot usage metrics fields](https://docs.github.com/en/copilot/reference/copilot-usage-metrics/metrics-api-fields)
- [Copilot usage metrics example schemas](https://docs.github.com/en/copilot/reference/copilot-usage-metrics/example-schema)
- [VS Code telemetry](https://code.visualstudio.com/docs/copilot/advanced#_telemetry)
- [VS Code settings reference](https://code.visualstudio.com/docs/configure/settings)
- [OpenTelemetry OTLP specification](https://opentelemetry.io/docs/specs/otlp/)

API behavior, permissions, and telemetry settings can change. Check [Provider compatibility](docs/API_COMPATIBILITY.md) and the linked official documentation before configuring your account.
