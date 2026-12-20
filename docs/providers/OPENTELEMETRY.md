# OpenTelemetry setup, step by step

For hosted setup without running a personal computer, start with
[Vercel + Neon deployment](../DEPLOYMENT.md). Set the ingest key and YAML values in
Vercel's dashboard; the local/Docker steps below remain an alternative.

There are two separate parts:

- **This server:** receives five supported OTLP/HTTP JSON delta metrics, authenticated
  with a secret you generate. Steps 1-5 configure and check the server.
- **VS Code monitoring:** can export telemetry to a private local file. Step 6 enables
  that monitoring, but does **not** automatically feed this server.

**Direct VS Code exporter-to-card integration is not verified.** Native exports may
need a translator for this server's limited metric format. Generating a key alone does
not resolve that compatibility gap.

## 1. Prepare the configuration files

Open the VS Code integrated terminal in the cloned repository's root directory.
Create the example copies only if the files do not already exist:

```bash
test -f .env || cp .env.example .env
test -f config/config.yml || cp config/config.example.yml config/config.yml
```

If you already have these files, edit them rather than replacing your existing settings.

## 2. Generate your server key

`OTEL_INGEST_TOKEN` is a shared secret **you create**, not a GitHub personal access
token and not a key obtained from VS Code or a website.

Run this command in your local terminal if OpenSSL is installed:

```bash
openssl rand -hex 32
```

It securely generates 32 random bytes and **prints a 64-character key** on one line.
Copy that entire output line. It is the value to paste into `.env` in step 3.
The command does not edit `.env`, start a server, or enable telemetry.

### Python alternative:

If the project's Python virtual environment already exists, this command is an
**alternative key generator**

```bash
.venv/bin/python -c "import secrets; print(secrets.token_urlsafe(32))"
```

If `.venv/bin/python` does not exist but Python 3 is installed, use:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

## 3. Paste the key into `.env`

Open `.env` in VS Code and set these values:

```dotenv
DATA_PROVIDER=opentelemetry
GITHUB_USERNAME=YOUR_ACTUAL_GITHUB_USERNAME
OTEL_INGEST_TOKEN=PASTE_THE_GENERATED_KEY_HERE
```

Replace both placeholders. Paste the key directly after `OTEL_INGEST_TOKEN=`, with
no spaces or extra lines. Save the file. `GITHUB_TOKEN` is not required for OTel mode.
Environment variables already set in your terminal override corresponding `.env` values.

On Linux/macOS, restrict access to the file:

```bash
chmod 600 .env
```

Keep `.env` out of version control. A client sending supported metrics uses this same
key in its `Authorization: Bearer <key>` header. You do not need this key for VS Code's
file exporter in step 6.

## 4. Enable and start the receiver

Open `config/config.yml`. Update the existing `data_source` section (do not add a
second section with the same name):

```yaml
data_source:
  provider: opentelemetry
  opentelemetry:
    enabled: true
    content_capture: false
    require_authentication: true
```

Keep other settings as needed. Content capture and unauthenticated ingestion cannot
be enabled. Save the file. If you are switching from a polling deployment, stop its
worker first:

```bash
docker compose --profile polling stop worker
```

Then start Docker Compose from the repository root:

```bash
docker compose up -d --build
curl --fail http://localhost:8000/ready
```

Do **not** use `--profile polling` when starting OTel: it receives events rather than
polling GitHub.

A successful readiness response confirms the server and storage are ready; it does
not confirm that any telemetry has arrived. An empty card is expected before ingestion.
Configure [HTTPS at a reverse proxy](../DEPLOYMENT.md) before accepting remote exports.

## 5. Optionally test the configured key locally

This check requires Python 3.12 or newer and the project's development environment. If you have not
created it, run these commands from the repository root:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
```

Then run:

```bash
.venv/bin/python -m pytest tests/live -k otel --run-live -rs
```

- **Passed:** the configured key works with a real receiver in the test process.
- **Skipped:** the output lists missing or placeholder configuration keys.
- **Failed:** inspect the reported configuration, authentication, or storage failure.

The test uses temporary migrated storage, not your running deployment. It does not
send data externally or add synthetic events to your real card. No running Docker
server is required for this test. It is always skipped in CI.

Passing validates the **server/key path only**, not a VS Code exporter or translator.

## 6. Optionally enable private file monitoring in VS Code

This is a separate diagnostic step; skip it if you only want to configure the receiver.

1. Create a private local directory outside the repository for telemetry output.
2. Open the Command Palette and select **Preferences: Open User Settings (JSON)**.
3. Merge the following settings into your existing settings object. Do not replace
   your other settings. For **Agent Host** sessions:

```json
{
  "chat.agentHost.otel.enabled": true,
  "chat.agentHost.otel.exporterType": "file",
  "chat.agentHost.otel.captureContent": false,
  "chat.agentHost.otel.outfile": "/ABSOLUTE/PRIVATE/PATH/copilot-otel.jsonl"
}
```

4. Replace the output path with an absolute path inside your private directory.
5. For **Local/extension-hosted** sessions instead, use the
   `github.copilot.chat.otel.` prefix in all four keys. Configure the runtime you use;
   older builds may not support these settings.
6. Save settings, restart the relevant session, and perform a small Chat/Agent interaction.
7. Inspect the output file locally. Do not upload raw telemetry or enable content/identity capture.

**The file is not automatically read by Copilot Stats.** Native exports can contain
traces, logs, protobuf, cumulative metrics, or different metric names. A verified
translator is still needed before connecting a native exporter to this receiver.
Do not assume setting an endpoint and key alone makes them compatible.

See the [official VS Code monitoring guide](https://code.visualstudio.com/docs/agents/guides/monitoring-agents)
for runtime-specific settings, protocols, and collector authentication.

## Accepted metrics and limitations

Compatible clients send `application/json` with `Authorization: Bearer <key>` to
`/metrics/otlp/v1/metrics`. See [Configuration](../CONFIGURATION.md#limited-otlp-json-ingestion)
for the exact envelope, units, limits, device IDs, and attribute allowlist.

Supported names are `otel.model_requests`, `otel.tokens.input`, `otel.tokens.output`,
`otel.chat_messages`, and `otel.agent_sessions`. Logs, traces, gauges, histograms,
cumulative sums, binary protobuf, and arbitrary metric names are rejected. A successful
`200` with `{}` means durable acceptance; duplicate point identities are upserted.
Invalid batches return `400`, missing/invalid keys `401`, rate limits `429`, and storage
failures `503`.

History starts at ingestion; there is no earlier activity backfill. Devices can have
distinct `service.instance.id` labels but share the installation's key. When replacing
that key, update all sending clients and recreate the server to load the changed `.env`:

```bash
docker compose up -d --force-recreate
```

Never put prompts, responses, code, paths, or secrets in allowed labels. Inline-completion
analytics, cached tokens, tool calls, and agent edits are not supported by the current
metric contract. See [compatibility](../API_COMPATIBILITY.md#vs-code-opentelemetry)
and [privacy, backups, and rotation](../DEPLOYMENT.md).
