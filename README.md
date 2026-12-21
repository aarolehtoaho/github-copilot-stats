# Copilot Stats

Show your GitHub Copilot usage as an SVG card in your GitHub profile README.
Choose one data provider, deploy your own instance, and embed its public URL.

**Recommended hosting:** Vercel + Neon PostgreSQL. Both services offer free plans with limits.

## Three providers, three card examples

The personal billing card below is **live account data**. The other two cards use
**synthetic demo values**, not real organization or telemetry activity.

<table>
  <tr>
    <th>Personal Billing</th>
    <th>Organization / Enterprise</th>
    <th>OpenTelemetry</th>
  </tr>
  <tr>
    <td width="33%" valign="top"><img src="https://github-copilot-stats.vercel.app/aarolehtoaho.svg" width="280" alt="Live personal billing statistics"></td>
    <td width="33%" valign="top"><img src="docs/demo/organisation.svg" width="280" alt="Organization statistics with synthetic demo values"></td>
    <td width="33%" valign="top"><img src="docs/demo/opentelemetry.svg" width="280" alt="OpenTelemetry statistics with synthetic demo values"></td>
  </tr>
</table>

| Choose | Best for | What it shows | Setup guide |
|---|---|---|---|
| **Personal billing** (`personal_billing`) | Personal accounts billed directly for Copilot | Monthly AI credits, billing amounts, models, and available token counts | [Personal billing](docs/providers/PERSONAL_BILLING.md) |
| **Organization / enterprise** (`organisation`) | Eligible accounts with a managed Copilot license | Daily interactions, code activity, models/languages, and available managed-report metrics | [Organization / enterprise](docs/providers/ORGANISATION.md) |
| **OpenTelemetry** (`opentelemetry`) | Users with a client producing compatible telemetry | Supported model requests, input/output tokens, chat messages, and agent sessions from ingestion onward | [OpenTelemetry](docs/providers/OPENTELEMETRY.md) |

**Use one provider per deployment.** Metrics differ by source and account.
OpenTelemetry currently requires compatible OTLP/HTTP JSON delta metrics.
Check [provider compatibility](docs/API_COMPATIBILITY.md) before choosing it.

## Get your own card

### 1. Fork this repository

Click **Fork** on GitHub. You can complete the hosted setup in your browser; cloning
the repository and installing Python or Docker are not required.

### 2. Set up your provider

Follow exactly one step-by-step guide:

- [Personal billing](docs/providers/PERSONAL_BILLING.md): create your GitHub token
  with **Plan: read**, then prepare the username and public YAML settings.
- [Organization / enterprise](docs/providers/ORGANISATION.md): confirm account
  eligibility, prepare an authorized token, and choose one organization or enterprise.
- [OpenTelemetry](docs/providers/OPENTELEMETRY.md): generate an ingest key and
  configure a compatible sender. It does not backfill historical GitHub activity.

### 3. Deploy to Vercel

Follow the [Vercel + Neon deployment guide](docs/DEPLOYMENT.md#recommended-vercel--neon-hosted-free-tiers):

1. Create a Neon database and copy its **direct connection string** with pooling off.
2. Import your fork into Vercel using the detected **FastAPI** framework.
3. Set Production environment variables: username, provider, database URL,
   `CRON_SECRET`, and your provider's credentials.
4. Paste the public configuration YAML into `PUBLIC_CONFIG_YAML` environment variable.
5. Deploy, then check `/ready` and `/config` on your production domain.
6. For billing/managed reports, manually run the first cron under
   **Observability → Schedules → Cron Jobs**, then check its logs and your card.
   OpenTelemetry receives data from its sender instead.

The build prepares storage, **not usage data**. An empty card before the first
collection or ingestion is normal. Billing/managed collection then runs daily;
opening the card never triggers collection.

### 4. Embed your card

Make the production deployment publicly accessible, then add this to your GitHub
profile README, replacing the project domain and username:

```markdown
![GitHub Copilot Stats](https://YOUR-PROJECT.vercel.app/YOUR_GITHUB_USERNAME.svg)
```

Use the stable production domain, not a preview deployment URL. GitHub caches
images, so updates may appear later than they do when opening the SVG directly.

## Customize and troubleshoot

- [Configuration](docs/CONFIGURATION.md): themes, layouts, history, filters,
  section visibility, and optional two-decimal display with `card.number_format: rounded`.
- [Deployment troubleshooting](docs/DEPLOYMENT.md#troubleshooting): empty/partial
  cards, database errors, cron authentication, and delayed updates.
- [Docker hosting](docs/DEPLOYMENT.md#alternative-docker-compose-on-a-server-or-locally)
  or [local Python setup](docs/LOCAL_SETUP.md): alternatives to Vercel.
- [Documentation index](docs/README.md): all user guides.

| Endpoint | Purpose |
|---|---|
| `/{username}.svg` | Your public card |
| `/api/{username}` | Exact statistics as JSON; can be disabled |
| `/config` | Effective public settings and defaults, without credentials |
| `/ready` | Database readiness and collection status |
| `/health` | Process health |

## Privacy and data

Keep tokens, database URLs, and ingest keys in private environment variables,
never in YAML, Git commits, or image URLs. Cards and enabled JSON statistics are
public; `/config` also exposes your non-secret presentation settings and filters.
Disable statistics JSON with `api.public_json.enabled: false` if needed.

History is limited to what your provider exposes and your deployment retains.
Gross usage, discounts, and net amounts are separate: zero net cost can still mean
real usage. No currency or missing metric is guessed. OpenTelemetry content capture
is forbidden; prompts, responses, and source code are not retained.
