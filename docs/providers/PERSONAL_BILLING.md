# Personal billing setup

[All guides](../README.md) · [Deployment](../DEPLOYMENT.md)

Use this provider when Copilot is billed directly to your personal GitHub account.
For a license managed by an organization, use the [managed-account guide](ORGANISATION.md).
Report access and available fields depend on your account and subscription.

## 1. Create a GitHub token

1. Sign in as the account whose card you want to display.
2. Open **Settings → Developer settings → Personal access tokens → Fine-grained tokens**.
3. Generate a token with your own account as resource owner and a suitable expiration.
4. Under account permissions, grant **Plan: read**. Do not grant unrelated permissions.
5. Copy the token privately; GitHub only displays it when created.

See [GitHub's billing requirements](https://docs.github.com/en/rest/billing/usage)
and [account compatibility](../API_COMPATIBILITY.md#personal-billing).

## 2. Prepare the environment variables

In Vercel, add these to the **Production environment**, not to a committed file:

| Variable | Value |
|---|---|
| `DATA_PROVIDER` | `personal_billing` |
| `GITHUB_USERNAME` | Your actual GitHub username |
| `GITHUB_TOKEN` | The token from step 1 |

The [deployment guide](../DEPLOYMENT.md) adds `DATABASE_URL` and `CRON_SECRET`.
For local/Docker hosting, put these values in a private `.env` instead.

## 3. Prepare the public configuration

Paste this complete document into Vercel's `PUBLIC_CONFIG_YAML`, replacing the username:

```yaml
app:
  username: YOUR_GITHUB_USERNAME
data_source:
  provider: personal_billing
  personal_billing:
    sync_interval: 24h
    backfill_months: 1
    include_ai_credits: true
    include_premium_requests: true
    include_total_usage: false
card:
  theme: dark
  layout: default
  number_format: rounded
```

Start with one month to keep the first collection short. After it works, increase
`backfill_months` up to 24 if desired. Enable total usage only if your account supports
enhanced billing. Report families can overlap and are not added together.
Secrets belong in their own environment variables, never in this document.

## 4. Deploy and collect

1. Follow [Vercel + Neon deployment](../DEPLOYMENT.md#recommended-vercel--neon-hosted-free-tiers).
2. Confirm `/ready` reports ready and `/config` shows the intended settings.
3. Manually run the first cron, then check its logs and reload your SVG.
4. Add the public SVG URL to your profile README.

Billing is monthly reporting, not a real-time event stream. Net zero may mean fully
discounted usage, not no usage. Token fields can be absent; amounts have no assumed
currency. A partial collection preserves successful reports and previous history.
See [troubleshooting](../DEPLOYMENT.md#troubleshooting) and
[collection settings](../CONFIGURATION.md#personal-billing-collection).
