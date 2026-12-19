# Copilot Stats

A self-hosted GitHub Copilot usage statistics card for your GitHub profile README.

Copilot Stats fetches per-user usage reports from GitHub's Copilot Usage Metrics REST API, stores historical data locally, and renders configurable SVG cards that you can embed in a GitHub README.

> **Important eligibility requirement:** This project uses GitHub's organization- or enterprise-scoped Copilot Usage Metrics API. It does not retrieve personal Copilot statistics for arbitrary GitHub accounts. You must have access to an organization or enterprise that has Copilot usage metrics enabled, and your token must have permission to read those metrics.

## Features

- Self-hosted. You deploy and operate your own instance.
- GitHub Copilot usage metrics fetched from the official GitHub REST API.
- Per-user reporting, filtered to the configured GitHub username.
- Local historical storage, with configurable display periods.
- SVG cards suitable for GitHub profile READMEs.
- JSON endpoint for raw normalized statistics.
- YAML configuration for metrics, sections, language/model/client filters, themes, and layout.
- Scheduled synchronization and manual refresh.
- Docker-based deployment.
- No central account or hosted service required.

The exact metrics available depend on the report type and the fields GitHub returns. Missing or unsupported fields are omitted or shown as unavailable, never fabricated.

## Preview

Add your deployed card to a README:

```markdown
![GitHub Copilot Stats](https://YOUR-INSTANCE.example.com/YOUR_GITHUB_USERNAME)
```

You can also use the explicit SVG route:

```markdown
![GitHub Copilot Stats](https://YOUR-INSTANCE.example.com/YOUR_GITHUB_USERNAME.svg)
```

## Requirements

- A GitHub organization or enterprise with Copilot usage metrics enabled.
- A GitHub account with permission to view that organization's Copilot metrics.
- A fine-grained personal access token (or another supported token type) with the required read permission.
- Docker Engine and Docker Compose for the recommended deployment, or Python 3.12+ for local development.
- A host with persistent storage. The database must survive container restarts and redeployments.

GitHub's current documentation lists the relevant fine-grained token permission as **Organization Copilot metrics: read** for organization reports. Enterprise reports require the corresponding enterprise-level permission. Classic PATs and OAuth app tokens have scope requirements documented by GitHub. See the official documentation linked below.

## Quick start

### 1. Fork this repository

1. Open the repository on GitHub.
2. Select **Fork**.
3. Choose your GitHub account as the destination.
4. Keep the fork public if you want to share your changes, or private if you prefer.
5. Clone your fork:

   ```bash
   git clone https://github.com/YOUR_GITHUB_USERNAME/copilot-stats.git
   cd copilot-stats
   ```

### 2. Create a GitHub token

Create a fine-grained personal access token in GitHub settings.

1. Open **Settings → Developer settings → Personal access tokens → Fine-grained tokens**.
2. Select **Generate new token**.
3. Set the resource owner to the organization whose Copilot metrics you want to read.
4. Grant the token access to the required organization.
5. Under organization permissions, grant **Copilot metrics: Read**.
6. Set an expiration date that suits your security policy.
7. Generate the token and copy it immediately.

The token owner must have permission to view the organization's Copilot metrics. Creating a token does not grant access that the account itself does not have.

For enterprise-scoped reports, use the appropriate enterprise permission and endpoint configuration described in GitHub's documentation.

### 3. Configure environment variables

Copy the example file:

```bash
cp .env.example .env
```

Edit `.env` and set at least:

```dotenv
GITHUB_TOKEN=github_pat_REPLACE_ME
GITHUB_ORG=your-organization
GITHUB_USERNAME=your-github-username
```

Never commit `.env`. The repository includes `.env` in `.gitignore`.

For a hosted deployment, add these values as secrets/environment variables in the hosting provider instead of uploading `.env`.

See `.env.example` for every supported variable and its default.

### 4. Configure the card

Copy the example configuration if the repository does not already provide an active config:

```bash
cp config/config.example.yml config/config.yml
```

Edit `config/config.yml`.

For example, set the displayed history period:

```yaml
stats:
  history:
    period: 28
```

Supported period values are defined by the application configuration schema. The intended built-in choices are `7`, `14`, `28`, `90`, `180`, `365`, and `all`. `all` means all history successfully collected and retained by your instance. GitHub's API history availability is limited, so `all` is not unlimited historical access.

You can also configure hidden metrics, ignored languages, models, features and clients, card theme, layout, and visible sections. See `config/config.example.yml` and the configuration reference in the implementation guide.

### 5. Start the application

With Docker Compose:

```bash
docker compose up -d --build
```

Check the health endpoint:

```bash
curl http://localhost:8000/health
```

Open the card:

```text
http://localhost:8000/YOUR_GITHUB_USERNAME
```

The first synchronization can take longer because the application may need to import historical daily reports. Follow the logs:

```bash
docker compose logs -f
```

### 6. Add the card to your GitHub profile

Open the repository named exactly `YOUR_GITHUB_USERNAME` in your GitHub account. Edit its `README.md` and add:

```markdown
![GitHub Copilot Stats](https://YOUR-DEPLOYED-DOMAIN/YOUR_GITHUB_USERNAME)
```

Replace the URL with the public URL of your deployment. Ensure the deployment is reachable over HTTPS.

## Deploying your own instance

The repository is designed for self-hosting. The recommended deployment is Docker Compose on a VPS or another host with persistent storage.

A supported platform-specific deployment guide should be maintained in `docs/deployment/`. Before choosing a platform, verify that it supports:
- A persistent disk/volume mounted for the SQLite database.
- A continuously running web service.
- A scheduled worker or scheduler process, or an external scheduler that calls the application's protected sync endpoint.
- HTTPS and configurable environment variables.

Do not deploy SQLite on an ephemeral filesystem. Data will be lost when the platform replaces the container.

## Configuration

The public configuration file is `config/config.yml`. It controls presentation and data selection, not secrets.

Typical settings include:

- Reporting period: 7, 14, 28, 90, 180, 365 days, or all locally retained history.
- Metrics: show or hide individual summary metrics.
- Sections: languages, models, features, IDEs, clients, CLI, agents, pull requests, and other fields supported by the selected report.
- Filters: ignored or included languages, models, features, IDEs, and clients.
- Appearance: dark/light theme, custom colors, compact/default/full layout.
- Card metadata: display name, title, footer, update timestamp, and reporting period.
- Cache and synchronization behavior where safe to expose as non-secret configuration.

The application must validate configuration at startup and report unknown keys clearly. Environment variables take precedence for secrets and deployment-specific values.

## Routes

The default route design is:

| Route | Description |
|---|---|
| `/{username}` | SVG card, suitable for Markdown image embedding |
| `/{username}.svg` | Explicit SVG card |
| `/api/{username}` | Normalized JSON statistics |
| `/health` | Liveness/readiness information without secrets |
| `/docs` | FastAPI OpenAPI documentation, configurable for production |

The instance is intended for one configured GitHub user and one configured organization/enterprise. A multi-user public hosting service is outside the initial scope.

## Data and privacy

- The GitHub token is a secret and must never appear in SVG output, JSON responses, logs, exception traces, or client-side code.
- The application stores only the metrics needed to render cards and support configured history.
- The application should not store signed report download URLs after downloading the report.
- The application should not expose raw organization-wide reports. It must filter records to `GITHUB_USERNAME` before persistence or API response.
- The JSON and SVG routes are public by default because GitHub README image embedding requires public access. Do not expose private or sensitive fields.
- Provide a configuration option to disable public JSON output while leaving the SVG route enabled.
- Use HTTPS in production.
- Back up the database if historical continuity matters.

## API limitations

GitHub's Copilot Usage Metrics API is not a public personal-account analytics API. It is scoped to an organization or enterprise and requires the appropriate role and token permissions.

Per-user reports are available as downloadable NDJSON reports. The REST endpoint returns short-lived download URLs; the application must download the report promptly and parse the NDJSON. The daily per-user endpoint supports historical dates within GitHub's documented availability window. The 28-day endpoint provides a rolling report, not arbitrary unlimited history.

Some metrics and breakdowns are only present in particular report types. Some fields can be null, absent, or empty. The application must preserve this distinction and never treat missing data as zero unless the metric definition explicitly supports that interpretation.

## Development

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
pytest
uvicorn app.main:app --reload
```

The exact commands should match the project's `pyproject.toml` and Docker configuration.

## Documentation

- [Implementation and AI agent guide](AGENT_IMPLEMENTATION_GUIDE.txt)
- [GitHub Copilot Usage Metrics REST API](https://docs.github.com/en/rest/copilot/copilot-usage-metrics)
- [Copilot usage metrics fields](https://docs.github.com/en/copilot/reference/copilot-usage-metrics/metrics-api-fields)
- [Example report schemas](https://docs.github.com/en/copilot/reference/copilot-usage-metrics/example-schema)
- [Usage metrics coverage and requirements](https://docs.github.com/en/copilot/reference/copilot-usage-metrics/usage-metrics-coverage)

## Contributing

Issues and pull requests are welcome. Keep API parsing tolerant of new fields, add tests for every supported report field, and update the documentation when configuration or behavior changes.

## License

Choose and add a license before publishing the repository. MIT is a reasonable option if you want others to fork, modify, and self-host the project.
