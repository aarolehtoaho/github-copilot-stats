# Local Python setup

[All guides](README.md) · [Docker alternative](DEPLOYMENT.md#alternative-docker-compose-on-a-server-or-locally)

Use this when you want to run your own local instance. For hosted operation without
an always-running computer, use [Vercel + Neon](DEPLOYMENT.md).

## 1. Prepare the application

Install Python 3.12 or newer, clone your fork, and run from the repository root:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
test -f .env || cp .env.example .env
test -f config/config.yml || cp config/config.example.yml config/config.yml
mkdir -p data
chmod 600 .env
```

## 2. Configure one provider

Follow the [provider guide](providers/README.md). Put credentials in `.env` and public
YAML in `config/config.yml`. Keep `DATABASE_URL=sqlite:///./data/copilot_stats.db`
for this local setup. Do not commit private files. Environment variables override `.env`.

## 3. Prepare storage and collect

```bash
.venv/bin/alembic upgrade head
.venv/bin/python -m scripts.sync_once
```

The collection command is for billing/managed reports. Skip it in OpenTelemetry mode:
data arrives through authenticated ingestion instead.

## 4. Start and check the server

```bash
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open `http://localhost:8000/ready`, `/config`, and `/YOUR_GITHUB_USERNAME.svg`.
Public reads do not collect data. For billing/managed reports, schedule the one-shot
collector yourself or use the separate polling worker described in [Configuration](CONFIGURATION.md).

Localhost cannot be embedded in a GitHub profile. Use hosted HTTPS or the
[server/reverse-proxy instructions](DEPLOYMENT.md#docker-https-and-shared-privacy-guidance)
before exposing a deployment to remote users or telemetry senders.
