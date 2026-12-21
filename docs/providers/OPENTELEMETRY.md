# OpenTelemetry setup

[All guides](../README.md) · [Deployment](../DEPLOYMENT.md)

**Advanced option:** this server receives a limited set of OTLP/HTTP JSON metrics.
It is not a verified plug-and-play connection to the stock VS Code Copilot exporter.
Choose [personal billing](PERSONAL_BILLING.md) if you want a personal-account card
without setting up a compatible telemetry sender.

## 1. Check your sender's compatibility

Before deploying, confirm your client can send:

- OTLP/HTTP **JSON**, not protobuf, traces, or logs.
- **Delta sums**, not cumulative counters, gauges, or histograms.
- The five supported metric names and units in [the receiver contract](../CONFIGURATION.md#limited-otlp-json-ingestion).
- An `Authorization: Bearer <key>` header over HTTPS.

Native VS Code output can use different names, signals, and encodings. A translator
may be required; this project does not currently provide a verified native exporter
translator. Do not assume entering an endpoint and key in VS Code will populate the card.

## 2. Generate an ingest key

Run this in a trusted local terminal:

```bash
openssl rand -hex 32
```

Copy the entire output privately. This is **your server's shared secret**, not a
GitHub token or a key obtained from VS Code. Generate a separate secret for Vercel's
`CRON_SECRET`; do not reuse the ingest key.

## 3. Prepare the environment variables

Add these to Vercel's **Production environment**:

| Variable | Value |
|---|---|
| `DATA_PROVIDER` | `opentelemetry` |
| `GITHUB_USERNAME` | Your actual GitHub username |
| `OTEL_INGEST_TOKEN` | The key from step 2 |

`GITHUB_TOKEN` is not required. The [deployment guide](../DEPLOYMENT.md) adds the
database URL and cron secret. For local/Docker hosting, put credentials in a private
`.env`; keep it out of version control.

## 4. Prepare the public configuration

Paste this into `PUBLIC_CONFIG_YAML`, replacing the username:

```yaml
app:
  username: YOUR_GITHUB_USERNAME
data_source:
  provider: opentelemetry
  opentelemetry:
    enabled: true
    content_capture: false
    require_authentication: true
card:
  theme: dark
  layout: default
  number_format: rounded
```

Content capture and unauthenticated ingestion cannot be enabled.

## 5. Deploy and connect your sender

1. Follow [Vercel + Neon deployment](../DEPLOYMENT.md#recommended-vercel--neon-hosted-free-tiers).
2. Confirm `/ready` is ready and `/config` shows telemetry enabled.
3. Configure your compatible client to send `application/json` to
   `https://YOUR-PROJECT.vercel.app/metrics/otlp/v1/metrics`.
4. Configure its bearer header with the ingest key, using the client's private secret
   storage. Never place the key in YAML, labels, or the endpoint URL.
5. Send supported metrics and inspect the client's response. `200` with `{}` means
   the batch was accepted into storage; reload your SVG and embed its public URL.

There is no historical backfill. The cron returns `event_driven` and does not fetch
telemetry. Each sending device/profile needs its own configuration; optional
`service.instance.id` labels distinguish devices using the same installation key.
Do not start the Docker polling profile for this provider.

## Troubleshooting and privacy

| Response | Meaning |
|---|---|
| `400` | Invalid batch, timestamps, metric names, units, or unsupported format |
| `401` | Missing or incorrect ingest key |
| `429` | Rate limit reached; respect `Retry-After` |
| `503` | Storage is unavailable; check `/ready` |

An empty card means no supported data has arrived, even if the server is ready.
Passing data through VS Code's file exporter alone does not send it to this server.
See the [official VS Code monitoring guide](https://code.visualstudio.com/docs/agents/guides/monitoring-agents)
for runtime-specific exporter settings, and [provider compatibility](../API_COMPATIBILITY.md#vs-code-opentelemetry).

Never export prompts, responses, source code, private paths, or secrets as labels.
Inline-completion analytics, cache tokens, tool calls, and agent edits are not supported
by the current five-metric contract. To rotate the key, update the server environment,
redeploy, and update every sending client. See [rotation and backups](../DEPLOYMENT.md#updating-rotation-and-backups).
