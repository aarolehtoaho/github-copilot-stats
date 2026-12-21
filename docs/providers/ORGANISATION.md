# Organization and enterprise setup

[All guides](../README.md) · [Deployment](../DEPLOYMENT.md)

Use this provider for an eligible managed Copilot license. You do not need to create
an organization to use [personal billing](PERSONAL_BILLING.md).

## 1. Confirm access and prepare a token

1. Ask your administrator to confirm eligibility and enable the Copilot usage metrics policy.
2. Choose **one** organization or enterprise that contains the configured user.
3. Obtain an authorized token with the required account role and scope-specific permissions:
   - Organization: fine-grained **View Organization Copilot Metrics** permission.
   - Enterprise: fine-grained **View Enterprise Copilot Metrics** permission.
4. Check [GitHub's current role and token requirements](https://docs.github.com/en/rest/copilot/copilot-usage-metrics)
   for your selected endpoint; personal billing permission does not grant this access.
5. Keep the token private.

## 2. Prepare the environment variables

Add these to Vercel's **Production environment**:

| Variable | Value |
|---|---|
| `DATA_PROVIDER` | `organisation` |
| `GITHUB_USERNAME` | The user whose statistics you want to show |
| `GITHUB_TOKEN` | Your authorized token |
| `GITHUB_ORGANISATION` | Your organization name |

For an enterprise, set `GITHUB_ENTERPRISE` **instead of** `GITHUB_ORGANISATION`.
Do not set both. The [deployment guide](../DEPLOYMENT.md) adds the database URL and
cron secret. Local/Docker hosting uses a private `.env` for the same values.

## 3. Prepare the public configuration

For an organization, paste this into `PUBLIC_CONFIG_YAML`, replacing the username:

```yaml
app:
  username: YOUR_GITHUB_USERNAME
data_source:
  provider: organisation
  organisation:
    scope: organisation
    sync_interval: 24h
    backfill_days: 28
    max_days_per_sync: 31
card:
  theme: dark
  layout: default
  number_format: rounded
```

For an enterprise, change only `scope` to `enterprise` and use the enterprise
environment variable from step 2. Leave target names out of YAML so the environment
selects them. Conflicting targets are rejected.

## 4. Deploy and check collection

1. Follow [Vercel + Neon deployment](../DEPLOYMENT.md#recommended-vercel--neon-hosted-free-tiers).
2. Confirm `/ready` is ready and `/config` shows the provider and scope.
3. Manually run the first cron and inspect its logs.
4. Reload the SVG and embed its public URL in your profile README.

Reports are filtered to your configured user before storage. Daily and rolling
reports are not added together. History is bounded to one year, no earlier than
2025-10-10, and `max_days_per_sync` limits work per invocation. Missing metrics are
omitted. Readiness confirms storage, not GitHub eligibility.

If report downloads are rejected because of a host, verify GitHub's source and set
an exact `download_allowed_hosts` DNS name in configuration, never a wildcard or
signed URL. Never share signed report links or send your token to report storage.
See [compatibility](../API_COMPATIBILITY.md#organization-and-enterprise-accounts)
and [troubleshooting](../DEPLOYMENT.md#troubleshooting).
