# User guides

[Back to Copilot Stats](../README.md)

## Start here

1. Choose one provider and follow its setup guide:
   - [Personal billing](providers/PERSONAL_BILLING.md): personal accounts billed directly for Copilot.
   - [Organization / enterprise](providers/ORGANISATION.md): eligible managed accounts.
   - [OpenTelemetry](providers/OPENTELEMETRY.md): compatible metric senders; no automatic historical backfill.
2. Follow [Vercel + Neon deployment](DEPLOYMENT.md#recommended-vercel--neon-hosted-free-tiers).
3. Collect or ingest data, then embed the public SVG URL in your profile README.

## Reference and alternatives

- [Provider compatibility](API_COMPATIBILITY.md): account requirements and supported data.
- [Configuration](CONFIGURATION.md): public YAML, environment precedence, card appearance, history, and API behavior.
- [Troubleshooting](DEPLOYMENT.md#troubleshooting): deployment, empty/partial cards, cron jobs, and caching.
- [Docker hosting](DEPLOYMENT.md#alternative-docker-compose-on-a-server-or-locally): persistent SQLite alternative.
- [Local Python setup](LOCAL_SETUP.md): run your own local instance without Docker.
- [Backups and rotation](DEPLOYMENT.md#updating-rotation-and-backups): maintain your hosted instance.
- [Card examples](demo/README.md): live versus synthetic preview data.

One deployment serves one configured user and one provider. Keep all credentials
private; only non-secret settings belong in public YAML.
