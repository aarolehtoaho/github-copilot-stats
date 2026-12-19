# Copilot Stats

A self-hosted GitHub Copilot statistics card for your GitHub profile README.

Copilot Stats supports three independent data providers. Choose exactly one during setup. Each provider has its own authentication, collection process, available metrics, and update schedule. The application uses a shared internal interface, but it does not pretend that the providers expose identical data. The SVG card is generated dynamically from the metrics available from the selected provider.

## Choose a data provider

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

The exact supported query parameters, response fields, API version, account eligibility, and token permissions must be checked against the current GitHub REST API documentation during implementation. The documented fine-grained token permission for personal billing usage is `Plan: read`. Do not assume every Copilot plan or benefit returns every field.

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

OpenTelemetry is a forward-looking event stream. It does not retrieve historical Copilot activity from before telemetry was enabled. Each VS Code installation or profile that should contribute data must be configured to export telemetry to the same Copilot Stats instance. Settings and event names can change; the implementation must validate against current official VS Code documentation and real fixture payloads.

OpenTelemetry does not guarantee visibility into every ordinary inline completion acceptance. Do not claim full inline-completion analytics unless the active VS Code/Copilot telemetry contract explicitly provides those events.

## Provider comparison

| Provider | Best suited for | Collection model | Historical data |
|---|---|---|---|
| Personal Billing API | Personal GitHub accounts | Scheduled API polling | Whatever history GitHub exposes through billing endpoints |
| Organisation / Enterprise API | Eligible managed accounts | Scheduled API polling and report downloads | Bounded by GitHub's report availability |
| OpenTelemetry | VS Code Chat/Agent activity | Events exported during use | Starts when telemetry collection is enabled |

Only one provider is active per installation. The providers share an application interface, not a common set of guaranteed metrics. The card displays only metrics supported by the selected provider and present in the collected data. An unavailable metric is omitted or explicitly marked unavailable, never shown as zero by assumption.

## Features

- Self-hosted. You fork and deploy your own instance.
- Three selectable, independent data providers.
- Shared provider interface and normalized storage contract.
- Provider-specific metric capabilities and card sections.
- Configurable history periods, filters, themes, and layouts.
- Dynamic SVG card for GitHub profile READMEs.
- JSON endpoint for normalized statistics, with sensitive fields excluded.
- Scheduled synchronization for API providers and event ingestion for OpenTelemetry.
- Docker Compose deployment and persistent local database.
- No central SaaS account required.

## Preview / embed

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
   git clone https://github.com/YOUR_GITHUB_USERNAME/copilot-stats.git
   cd copilot-stats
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

For `organisation`, configure the organization or enterprise identifier and the appropriate token/role permissions. See `docs/providers/organisation.md`.

For `opentelemetry`, configure the collector endpoint and a per-instance or per-device ingestion credential. Then configure each VS Code environment to export OTLP data to that endpoint. See `docs/providers/opentelemetry.md`.

Do not enable multiple providers in one installation. Provider selection is explicit and validated at startup.

### 3. Configure the card

Copy the public configuration template if needed:

```bash
cp config/config.example.yml config/config.yml
```

Configure the history period, visible sections, metric filters, theme, layout, and cache settings. Provider-specific settings belong under their provider section. Secrets belong in environment variables, never in the public YAML file.

`all` means all history successfully collected and retained by this installation, subject to the selected provider's source history limits. For OpenTelemetry, it starts at the time collection begins.

### 4. Deploy

```bash
docker compose up -d --build
curl http://localhost:8000/health
```

For the implemented personal billing collector, initialize the database and collect reports:

```bash
docker compose exec copilot-stats alembic upgrade head
docker compose exec copilot-stats python -m scripts.sync_once
```

Collection is currently an explicit CLI operation, not an automatic web-startup task. Schedule repeated invocations for updates; the default six-hour attempt interval and historical checkpoints prevent unnecessary polling. See `docs/CONFIGURATION.md` for backfill and optional report settings. The provider is tested with documentation-derived fixtures; live account eligibility and real captured reports remain validation prerequisites before relying on it in production. Rendering and public statistics routes remain later roadmap phases.

Use a persistent volume for the database. Configure HTTPS for public deployments. See `docs/DEPLOYMENT.md`.

### 5. Embed the card

Add this to the profile README repository named after your GitHub username:

```markdown
![GitHub Copilot Stats](https://YOUR-DEPLOYED-DOMAIN/YOUR_GITHUB_USERNAME)
```

## Configuration overview

The public YAML config controls presentation and non-secret behavior. Environment variables control secrets and deployment-specific values.

Example:

```yaml
app:
  username: your-github-username

data_source:
  provider: personal_billing

stats:
  history:
    period: 30

card:
  theme: dark
  layout: default
  show_updated_at: true
  sections:
    models: true
    token_usage: true
    billing: true
    languages: true
    agent_activity: true
```

The example sections are capability-gated. A section appears only when the selected provider supports it and usable data exists. The implementation must document the exact schema in `config/config.example.yml` and `docs/CONFIGURATION.md`.

## Routes

| Route | Description |
|---|---|
| `/{username}` | SVG card |
| `/{username}.svg` | Explicit SVG card |
| `/api/{username}` | Normalized JSON statistics and capability metadata |
| `/health` | Health status without secrets |
| `/ready` | Readiness including provider initialization status, without secrets |
| `/metrics/otlp/v1/metrics` | OpenTelemetry ingestion endpoint, only when that provider is selected |

The initial product is a single-user self-hosted instance. It is not a public multi-tenant SaaS. The configured username must match the identity validated by the selected provider where the provider supports identity verification.

## Data, privacy, and security

- Never expose GitHub tokens, ingestion credentials, OTLP headers, signed report URLs, or raw provider payloads through public routes or logs.
- Do not collect prompt or response content. OpenTelemetry content capture must be disabled by default and the application must reject or discard content attributes unless an explicit future feature is designed with clear consent.
- Filter organization reports to the configured user before persistence.
- Store only the metric fields required for history and rendering.
- Public SVG output must contain only aggregate statistics approved for display.
- Public JSON output must be configurable and must exclude secrets and sensitive raw events.
- Use HTTPS and rotate credentials if exposed.
- Persist the database volume and back it up if history matters.
- Authenticate and rate-limit the OpenTelemetry ingestion endpoint. Do not expose an unauthenticated write endpoint.

## Important metric semantics

- Gross usage, discounts, net quantity, and net billed amount are distinct. A zero net amount does not mean zero usage.
- Token input, output, image, cache-read, and cache-write counts must remain separate.
- Billing reports may aggregate usage by model and month. Do not infer request counts from token totals.
- Organisation reports and personal billing reports have different semantics. Do not combine their totals as if they were equivalent.
- OpenTelemetry event counts are not necessarily equivalent to GitHub billing request counts.
- Missing, unsupported, null, and zero values must remain distinct.
- Provider-specific history boundaries must be visible in the API and card metadata.

## Development

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e "[dev]"
pytest
uvicorn app.main:app --reload
```

See `AGENT_IMPLEMENTATION_GUIDE.txt` for the complete implementation contract, phases, data model, API requirements, security rules, and tests.

## Official documentation

- [GitHub REST API: Billing](https://docs.github.com/en/rest/billing/usage)
- [GitHub REST API: Copilot Usage Metrics](https://docs.github.com/en/rest/copilot/copilot-usage-metrics)
- [Copilot usage metrics fields](https://docs.github.com/en/copilot/reference/copilot-usage-metrics/metrics-api-fields)
- [Copilot usage metrics example schemas](https://docs.github.com/en/copilot/reference/copilot-usage-metrics/example-schema)
- [VS Code telemetry](https://code.visualstudio.com/docs/copilot/advanced#_telemetry)
- [VS Code settings reference](https://code.visualstudio.com/docs/configure/settings)
- [OpenTelemetry OTLP specification](https://opentelemetry.io/docs/specs/otlp/)

API behavior, permissions, endpoint paths, and telemetry attributes can change. Verify the current official documentation during implementation and record the checked API version and date in `docs/API_COMPATIBILITY.md`.
