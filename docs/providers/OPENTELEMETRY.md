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
