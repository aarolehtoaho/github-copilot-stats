# Limited OpenTelemetry receiver setup

This is an authenticated OTLP/HTTP **JSON delta-sum** receiver, not a verified direct
VS Code exporter integration. A stock exporter may require an explicit translation;
do not enable content capture or assume its native metric names are accepted.

Copy the root examples and set:

```dotenv
DATA_PROVIDER=opentelemetry
GITHUB_USERNAME=your-github-username
OTEL_INGEST_TOKEN=REPLACE_WITH_A_HIGH_ENTROPY_SECRET
```

Set `data_source.provider: opentelemetry` and
`data_source.opentelemetry.enabled: true` in YAML. Keep `content_capture: false`
and `require_authentication: true`; unsafe values are rejected.

## Where the key comes from

`OTEL_INGEST_TOKEN` is a secret **you generate for this server**, not a GitHub token
and not a key issued by VS Code. Generate it locally, paste the result into `.env`,
and never share it or commit it:

```bash
.venv/bin/python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Only clients sending the supported metrics to this installation need that same bearer
secret. File-based VS Code monitoring below does not need a server key.

## Enabling monitoring in VS Code

Open **Preferences: Open User Settings (JSON)** from the Command Palette. For Agent
Host sessions, the current official guide documents these experimental user settings:

```json
{
  "chat.agentHost.otel.enabled": true,
  "chat.agentHost.otel.exporterType": "file",
  "chat.agentHost.otel.captureContent": false,
  "chat.agentHost.otel.outfile": "/ABSOLUTE/PRIVATE/PATH/copilot-otel.jsonl"
}
```

Replace the path with a private local file. For Local/extension-hosted sessions, use
the `github.copilot.chat.otel.` prefix instead of `chat.agentHost.otel.`. Configure only
the runtime you use; older builds may not support these settings. Restart the relevant
session after changing settings and perform a small Chat/Agent interaction. Inspect
output **locally**; do not upload raw traces or enable content/identity capture.

This enables VS Code monitoring, **not automatic statistics ingestion into this app**.
Native exports can include traces, logs, protobuf, cumulative metrics, and different
names. This application currently accepts only the five JSON delta metrics listed below.
A verified translator is still needed before pointing a native exporter at this server.
Do not assume setting an endpoint and key alone will make native exports compatible.
See the [official monitoring guide](https://code.visualstudio.com/docs/agents/guides/monitoring-agents)
for runtime-specific settings, protocols, and collector authentication.

## Optional local key/receiver check

With `GITHUB_USERNAME` and `OTEL_INGEST_TOKEN` set locally:

```bash
python -m pytest tests/live -k otel --run-live -rs
```

The check uses your key with a real receiver and temporary migrated database in this
process. It verifies unauthorized rejection, authenticated acceptance, and aggregate
output without sending data externally or modifying your running installation. Missing
or placeholder values are reported as skips. It is always skipped in CI. A passing
check validates the server/key path, **not your VS Code exporter or translation**.

## Start the receiver

```bash
docker compose up -d --build
curl --fail http://localhost:8000/ready
```

Do **not** enable the polling profile. Configure HTTPS at the reverse proxy before
accepting remote exports. Send `application/json` with `Authorization: Bearer <token>`
to `/metrics/otlp/v1/metrics`. The exact accepted envelope, units, limits, device IDs,
and attribute allowlist are documented in [Configuration](../CONFIGURATION.md#limited-otlp-json-ingestion).

Supported names are `otel.model_requests`, `otel.tokens.input`, `otel.tokens.output`,
`otel.chat_messages`, and `otel.agent_sessions`. Logs, traces, gauges, histograms,
cumulative sums, binary protobuf, and arbitrary metric names are rejected. A successful
`200` with `{}` means durable acceptance; duplicate point identities are upserted.
Unsupported/invalid batches return `400`, missing/invalid tokens `401`, rate limits
`429`, and storage failures `503`.

History begins at ingestion; there is no earlier activity backfill. Devices may use
distinct `service.instance.id` labels but share this installation's credential. Rotate
that credential for all devices together. Never put prompts, responses, code, paths,
or secrets in allowed labels. Inline-completion analytics, cached tokens, tool calls,
and agent edits are not supported by this receiver's current metric contract.

See [compatibility and runtime references](../API_COMPATIBILITY.md#vs-code-opentelemetry)
and [HTTPS, privacy, backups, and rotation](../DEPLOYMENT.md).
