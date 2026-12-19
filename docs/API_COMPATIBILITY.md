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

Re-verified for Phase 4: all three personal billing endpoints document `Plan` user permission (read) for fine-grained PATs and GitHub App user access tokens. Token/account eligibility must still be validated on a live account before production use.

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

- Personal endpoint availability and account/token eligibility require live validation; the documented fine-grained permission is confirmed as `Plan: read`.
- Organization and enterprise schemas must be exercised with redacted fixtures rather than inferred from candidate fields.
- No live VS Code/Copilot fixture or tested VS Code version is recorded yet.
- No verified event attribute list is sufficient for claims of inline-completion acceptance.
- The implementation will support no more than the contracts and fixtures verified in each phase.

## internal contracts

The shared provider protocol separates explicit collection from capability and health inspection. The registry initializes only the selected provider factory. Concrete provider adapters remain scheduled for Phases 4, 5, and 6; an unregistered provider fails explicitly rather than returning fabricated data.

The initial internal metric registry contains definitions for the documented personal billing field families:

| Keys | Meaning | Unit |
|---|---|---|
| `billing.ai_credits.gross_quantity`, `billing.ai_credits.discount_quantity`, `billing.ai_credits.net_quantity` | Separate source quantities, never inferred request counts | Supplied by the source |
| `billing.amount.gross`, `billing.amount.discount`, `billing.amount.net` | Separate source amounts | Supplied by the source; currency is never assumed |
| `tokens.input`, `tokens.output`, `tokens.image_input`, `tokens.image_output`, `tokens.cache_read`, `tokens.cache_write` | Separate token categories | `tokens` |
| `billing.premium_requests.quantity` | Quantity explicitly reported by the premium request endpoint | Supplied by the source |

These definitions are not capability declarations or a guarantee of account-level availability. Organization and telemetry metric mappings will be registered only with their verified adapter fixtures. Numeric values use Decimal; missing values remain null and verified zeros remain zero. Collection results cannot mix providers, and observations carry either a period interval or an event timestamp, with timezone-aware UTC timestamps.

Observation dimensions and provenance metadata use allowlisted keys. Arbitrary payloads, signed download URLs, prompts, and response content have no persistence field. Adapters must still validate and minimize the values placed in allowed fields. Collection checkpoints are internal operational state, not public API data.

Database history is retained under its original provider identifier when the selected provider changes. Repository reads are explicitly provider-scoped, and idempotency is scoped to provider, metric, and source key. Decimal values are stored losslessly as text to avoid SQLite floating-point conversion. Apply the initial schema with `alembic upgrade head`; migrations are not automatically run by the web application in this phase.

## Phase 4 personal billing implementation

Re-checked official [billing usage documentation](https://docs.github.com/en/rest/billing/usage?apiVersion=2026-03-10) on 2026-12-19. The client uses API version `2026-03-10`, `Accept: application/vnd.github+json`, bearer authentication, and explicit `year`/`month` queries. These endpoints document no pagination parameters or paginated response contract; the implementation does not invent pagination. Redirects are not followed and the bearer token is sent only to the fixed GitHub API origin. `/user` verifies the configured identity before collection.

The AI-credit and premium-request reports use `timePeriod`, `user`, and `usageItems`. Their monthly filter is checked when the response supplies a month. The documented examples sometimes supply only a year; such responses use the explicitly requested month, but cannot independently prove that GitHub honored the filter. Day-filtered and mismatched periods are rejected. The optional enhanced-billing total usage endpoint instead supplies dated items, which are validated against the requested month and grouped into monthly observations. Non-Copilot products and repository names are discarded.

All gross, discount, and net values remain distinct. Premium-request gross quantity uses `billing.premium_requests.quantity`; discount and net quantity use `billing.premium_requests.discount_quantity` and `billing.premium_requests.net_quantity`. Premium-request amounts use `billing.premium_requests.amount.{gross,discount,net}`. The opt-in total usage report uses `billing.usage.quantity` and `billing.usage.amount.{gross,discount,net}`. AI-credit amounts retain `billing.amount.{gross,discount,net}`. These report families can overlap and must not be combined as equivalent totals.

The verified schemas do not specify currency. Amount observations therefore use `source_amount`, never an assumed USD or other currency. Quantity units come from `unitType`. Input/output/image/cache token categories are mapped only from their explicit fields. Missing/null fields are omitted and zero is preserved. Duplicate rows with the same dimensions are summed exactly; if a contributing row lacks a field, that grouped metric is omitted instead of treating the unknown value as zero. Model strings are preserved verbatim. `price_per_unit` and `report_type` dimensions distinguish source tiers and reports.

Manual collection is available through `python -m scripts.sync_once`, after `alembic upgrade head`. The default window is the current month plus 23 preceding months. Successful older months are revisited after seven days, while the current month is fetched on every due invocation. Checkpoints are persisted per report/month in the same transaction as observations. Successful refreshes remove obsolete fields and rows but preserve unchanged observation identities; failed reports never erase prior data or advance their checkpoints. Operational state records sanitized error categories only. The web process does not yet launch a scheduler.

HTTP tests cover precision-preserving JSON decoding, identity validation, permission/plan failures, bounded transient retries, rate-limit deadlines, and credential-safe errors. Parser fixtures under `tests/fixtures/personal_billing` are explicitly derived from official examples and synthetic schema edge cases, not captured from a live account. No live GitHub token, eligible account, or real redacted report was exercised in this phase. Live access, source monthly-filter behavior, and real-fixture validation remain open production gates; no claim is made that every Pro/Student benefit exposes these reports.
