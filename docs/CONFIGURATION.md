# Configuration

## Provider precedence

`DATA_PROVIDER` in the environment overrides `data_source.provider` in YAML. A deployment must still select exactly one provider.

The public YAML file is for non-secret behavior. Secrets remain in environment variables:

- `GITHUB_TOKEN` for personal billing or organization/enterprise access
- `OTEL_INGEST_TOKEN` for OpenTelemetry ingestion
- `APP_SECRET_KEY` for application security

## Provider requirements

| Provider | Required environment |
|---|---|
| `personal_billing` | `GITHUB_USERNAME`, `GITHUB_TOKEN`, `DATA_PROVIDER=personal_billing` |
| `organisation` | `GITHUB_USERNAME`, `GITHUB_TOKEN`, and exactly one of `GITHUB_ORGANISATION` or `GITHUB_ENTERPRISE` |
| `opentelemetry` | `GITHUB_USERNAME`, `OTEL_INGEST_TOKEN`, `DATA_PROVIDER=opentelemetry` |

## Files

- [.env.example](../.env.example) contains deployment placeholders.
- [config/config.example.yml](../config/config.example.yml) contains the complete public schema.
- Unknown YAML keys are rejected.

Validate the public configuration and environment:

```bash
.venv/bin/python scripts/validate_config.py
```
