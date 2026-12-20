# Personal billing setup

Use a GitHub account billed directly for Copilot, not a managed organization license.
Create a fine-grained token owned by that account with **Plan: read**. Endpoint access
depends on account eligibility; synthetic tests do not establish access for your account.

Copy the root environment and YAML examples, then set:

```dotenv
DATA_PROVIDER=personal_billing
GITHUB_USERNAME=your-github-username
GITHUB_TOKEN=github_pat_REPLACE_ME
```

Keep `data_source.provider: personal_billing` in YAML. The default configuration
collects AI credits and premium requests every six hours, with up to 24 months of
monthly backfill. Enable `include_total_usage` only if your account has enhanced
billing access; its overlapping metrics are not added to AI-credit totals.

```bash
docker compose --profile polling up -d --build
curl --fail http://localhost:8000/ready
docker compose logs worker
```

Open `http://localhost:8000/your-github-username.svg`. Gross, discounts, and net values
are separate; discounted net zero is not zero usage. Token fields may be absent.
Amounts have no assumed currency. Failed collections retain previously collected data.
The token identity must match the configured username. Use separate storage when
changing accounts rather than mixing history.

See [collection options](../CONFIGURATION.md), [account compatibility](../API_COMPATIBILITY.md),
and [HTTPS, backups, and credential rotation](../DEPLOYMENT.md).
