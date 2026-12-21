# Provider Compatibility

[All user guides](README.md) · [Choose a provider](providers/README.md)

Use this guide to check account eligibility, permissions, and data limitations before configuring Copilot Stats.

## Available features

Personal billing and organization/enterprise collection, local storage, live SVG cards, and the public statistics API are available. Synthetic previews include [personal billing](demo/personal-billing.svg), [organization](demo/organisation.svg), and [OpenTelemetry](demo/opentelemetry.svg). An authenticated OTLP JSON receiver accepts an explicitly limited metric contract; it does not establish direct VS Code exporter compatibility.

## Personal billing

Personal billing reports apply to Copilot usage billed directly to your GitHub account. They do not include a Copilot license managed and billed by an organization or enterprise. Access can vary by subscription or benefit; confirm that your account can retrieve the reports you enable.

- Use a fine-grained personal access token with the **Plan: read** user permission, owned by the configured account. GitHub also documents GitHub App user access tokens for these endpoints.
- Set `GITHUB_USERNAME` to the account identified by the token. Collection rejects a different account.
- Requests use GitHub REST API version `2026-03-10`.

| Report | Endpoint | Limits |
|---|---|---|
| AI credits | `/users/{username}/settings/billing/ai_credit/usage` | Up to 24 months of source history; optional token fields may be absent. |
| Premium requests | `/users/{username}/settings/billing/premium_request/usage` | Up to 24 months of source history; separate from AI-credit usage. |
| Total billing usage | `/users/{username}/settings/billing/usage` | Requires access to GitHub's enhanced billing platform; disabled by default. Copilot Stats retains Copilot products only. |

Reports are collected by month and can change after collection. Missing data is not treated as zero. Gross usage, discounts, and net billed amounts are separate measurements; a zero net amount does not mean zero usage. Report totals can overlap and should not be added together. Token categories remain separate and are not converted into request counts.

The report schema does not specify a currency, so amounts are not labeled as USD or another assumed currency. If GitHub omits a month from the response, collection uses the month requested; day-filtered and mismatched periods are rejected.

See [Configuration](CONFIGURATION.md) for report selection, backfill, manual collection, and update intervals. GitHub's [billing usage documentation](https://docs.github.com/en/rest/billing/usage?apiVersion=2026-03-10) describes current endpoint requirements.

## Organization and enterprise accounts

Organization/enterprise collection downloads reports and filters records to the configured username before storage. Personal billing is not a substitute for usage billed to a managed account.

GitHub's managed-account reports require an eligible organization or enterprise, the appropriate role and token permissions, and an enabled Copilot usage metrics policy. Organization and enterprise permissions differ. Report availability is bounded, and rolling 28-day reports overlap daily history rather than representing additional usage.

Consult GitHub's [Copilot usage metrics documentation](https://docs.github.com/en/rest/copilot/copilot-usage-metrics?apiVersion=latest) for account eligibility, permissions, and report retention.

## VS Code OpenTelemetry

The receiver supports OTLP/HTTP JSON delta sums for the five allowlisted metric names documented in [Configuration](CONFIGURATION.md). Cumulative counters, gauges, histograms, logs, traces, binary protobuf, and arbitrary metric names are not supported. Direct VS Code/Copilot exporter field and metric-name mapping is unverified; do not assume a stock exporter can send compatible data without an explicit translation.

Telemetry collects activity only after it is enabled. It cannot retrieve earlier usage, and each VS Code installation or profile needs its own exporter configuration. Agent Host and local/extension-hosted sessions use different settings. Available events and token fields depend on the runtime and Copilot extension version; ordinary inline-completion acceptance is not guaranteed.

Keep content capture disabled and do not export prompts, responses, or source code. See the official [VS Code monitoring guide](https://code.visualstudio.com/docs/agents/guides/monitoring-agents) and [GitHub Copilot OpenTelemetry reference](https://docs.github.com/en/copilot/reference/enterprise-administrators/opentelemetry-reference) for runtime requirements.
