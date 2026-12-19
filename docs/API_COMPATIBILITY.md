# API and Telemetry Compatibility

Validated: 2026-12-19

This file records only contracts checked from official documentation. Contracts are not guaranteed to remain stable; re-check before implementing provider network or OTLP code.

## GitHub REST API

| Area | Checked contract | Source |
|---|---|---|
| API version | `2026-03-10` is documented for billing and Copilot usage metric examples | [Billing usage](https://docs.github.com/en/rest/billing/usage?apiVersion=2026-03-10), [Copilot usage metrics](https://docs.github.com/en/rest/copilot/copilot-usage-metrics?apiVersion=latest) |
| Personal AI credit usage | `GET /users/{username}/settings/billing/ai_credit/usage` | [Billing usage](https://docs.github.com/en/rest/billing/usage?apiVersion=2026-03-10) |
| Personal premium request usage | `GET /users/{username}/settings/billing/premium_request/usage` | [Billing usage](https://docs.github.com/en/rest/billing/usage?apiVersion=2026-03-10) |
| Personal total usage | `GET /users/{username}/settings/billing/usage` | [Billing usage](https://docs.github.com/en/rest/billing/usage?apiVersion=2026-03-10) |
| Personal billing history | User AI-credit and premium-request reports document up to 24 months of accessible data | [Billing usage](https://docs.github.com/en/rest/billing/usage?apiVersion=2026-03-10) |
| Personal AI-credit fields | Year/month/day, user, product, SKU, model, unit type, gross/discount/net quantities and amounts, and token categories | [Billing usage](https://docs.github.com/en/rest/billing/usage?apiVersion=2026-03-10) |

Known personal-account candidate permission is `Plan: read`, but the exact permission is endpoint-specific and must be confirmed in the live endpoint documentation before implementation.

Personal billing endpoints are not applicable to Copilot licenses billed through an organization or enterprise. Such usage must use organization or enterprise reports.

## GitHub Copilot usage metrics

| Area | Checked contract | Source |
|---|---|---|
| Organization policy | The Copilot usage metrics policy must be enabled everywhere for the enterprise | [Copilot usage metrics](https://docs.github.com/en/rest/copilot/copilot-usage-metrics?apiVersion=latest) |
| Organization users, 1 day | `GET /orgs/{org}/copilot/metrics/reports/users-1-day?day=YYYY-MM-DD` | [Copilot usage metrics](https://docs.github.com/en/rest/copilot/copilot-usage-metrics?apiVersion=latest) |
| Organization users, 28 days | `GET /orgs/{org}/copilot/metrics/reports/users-28-day/latest` | [Copilot usage metrics](https://docs.github.com/en/rest/copilot/copilot-usage-metrics?apiVersion=latest) |
| Enterprise users, 1 day | `GET /enterprises/{enterprise}/copilot/metrics/reports/users-1-day?day=YYYY-MM-DD` | [Copilot usage metrics](https://docs.github.com/en/rest/copilot/copilot-usage-metrics?apiVersion=latest) |
| Enterprise users, 28 days | `GET /enterprises/{enterprise}/copilot/metrics/reports/users-28-day/latest` | [Copilot usage metrics](https://docs.github.com/en/rest/copilot/copilot-usage-metrics?apiVersion=latest) |
| Signed downloads | Report endpoints return short-lived `download_links`; reports are NDJSON | [Copilot usage metrics](https://docs.github.com/en/rest/copilot/copilot-usage-metrics?apiVersion=latest) |
| Report retention | Enterprise and organization user reports document availability from 2025-10-10 for up to one year | [Copilot usage metrics](https://docs.github.com/en/rest/copilot/copilot-usage-metrics?apiVersion=latest) |
| Organization permissions | Fine-grained `View Organization Copilot Metrics`; classic/OAuth tokens require `read:org` | [Copilot usage metrics](https://docs.github.com/en/rest/copilot/copilot-usage-metrics?apiVersion=latest) |
| Enterprise permissions | Fine-grained `View Enterprise Copilot Metrics`; classic/OAuth alternatives include `manage_billing:copilot` or `read:enterprise` | [Copilot usage metrics](https://docs.github.com/en/rest/copilot/copilot-usage-metrics?apiVersion=latest) |

Implementation must not add rolling 28-day snapshots to daily observations. Reports contain one NDJSON record per user/day in 28-day user reports, but the snapshot is an overlapping reporting view.

Confirmed per-user field families include `ai_credits_used`, explicit interaction and code generation/acceptance counts, LOC sums, pull requests, IDE/client/model/feature breakdowns, CLI/app totals, custom-agent/MCP/plugin/skill/slash-command data, and VS Code agent totals. Availability varies by report and telemetry coverage.

## VS Code and Copilot OpenTelemetry

The current official VS Code guide distinguishes Agent Host sessions from the Local/extension harness:

- Agent Host settings: experimental `chat.agentHost.otel.*` settings.
- Local and extension-hosted sessions: `github.copilot.chat.otel.*` settings.
- Standard OTel environment variables and enterprise-managed settings apply across both runtimes.
- OTel is off by default.
- Content capture is disabled by default.
- HTTP OTLP and gRPC OTLP are documented; HTTP routes and body encodings must be tested before code is finalized.
- Current runtime HTTP protocol documentation includes `http/json` and `http/protobuf`.
- The verified documentation does not provide a stable guarantee of an inline-completion acceptance event.

Source: [Monitor agent usage with OpenTelemetry](https://code.visualstudio.com/docs/agents/guides/monitoring-agents)

Additional runtime contract: [GitHub Copilot OpenTelemetry reference](https://docs.github.com/en/copilot/reference/enterprise-administrators/opentelemetry-reference)

Important implementation gap: no VS Code or Copilot extension build was available in this repository audit to capture a real redacted fixture. Fixture and settings validation remain a Phase 6 prerequisite.

## OTLP protocol

The metrics route is `/v1/metrics`. OTLP/HTTP supports binary Protobuf and JSON Protobuf according to the `Content-Type` header. Gzip is supported by the protocol. Servers must enforce request size limits and acknowledge successful batch acceptance.

Source: [OTLP specification](https://opentelemetry.io/docs/specs/otlp/)

## Known gaps and implementation gates

- Personal endpoint availability and exact fine-grained permission names require live account/token validation.
- Organization and enterprise schemas must be exercised with redacted fixtures rather than inferred from candidate fields.
- No live VS Code/Copilot fixture or tested VS Code version is recorded yet.
- No verified event attribute list is sufficient for claims of inline-completion acceptance.
- The implementation will support no more than the contracts and fixtures verified in each phase.
