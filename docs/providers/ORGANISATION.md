# Organization and enterprise setup

For hosted deployment without a personal computer, follow [Vercel + Neon](../DEPLOYMENT.md).
Enter the values below in Vercel's dashboard; Docker/local commands are alternatives.

Use an eligible organization/enterprise with Copilot usage metrics policy enabled.
The token needs the selected scope's metrics permission and the appropriate account
role. Verify current requirements in GitHub's [usage metrics documentation](https://docs.github.com/en/rest/copilot/copilot-usage-metrics).
Personal billing access alone does not grant managed-account report access.

Copy the root examples and set:

```dotenv
DATA_PROVIDER=organisation
GITHUB_USERNAME=your-github-username
GITHUB_TOKEN=github_pat_REPLACE_ME
GITHUB_ORGANISATION=your-organization
```

Set `data_source.provider: organisation` in YAML. Under `data_source.organisation`,
keep `scope: organisation` and set `organisation` to the same target (or leave it
null to use the environment). For an enterprise, set `GITHUB_ENTERPRISE` instead,
unset `GITHUB_ORGANISATION`, set YAML `scope: enterprise`, and leave YAML
`organisation: null`. Exactly one target is allowed; explicit conflicts are errors.

```bash
docker compose --profile polling up -d --build
curl --fail http://localhost:8000/ready
docker compose logs worker
```

Reports are filtered to `GITHUB_USERNAME` before persistence. The default attempt
interval is 24 hours; backfill is bounded to the past year, no earlier than
2025-10-10, and to `max_days_per_sync` per invocation (31 by default).
Rolling reports replace daily snapshots rather than adding overlapping totals.
Optional missing metrics are omitted. Managed-account metrics remain separate from
personal billing and telemetry semantics.

If GitHub returns a download host not accepted by the collector, verify the source
and configure an exact `download_allowed_hosts` DNS name, never a wildcard or URL.
Do not log signed report URLs or forward your GitHub token to report storage.

See [configuration](../CONFIGURATION.md), [compatibility](../API_COMPATIBILITY.md),
and [deployment](../DEPLOYMENT.md). Readiness verifies storage, not live eligibility;
check worker logs for sanitized collection failures.

Optional local validation:

```bash
python -m pytest tests/live -k managed --run-live -rs
```

The check reads `.env` (environment overrides it), makes bounded real report requests,
and validates normalization without modifying your database or saving reports. It
skips if no organization/enterprise target or credentials are configured, so personal
users do not need a managed account. Configured access failures are sanitized test
failures, not silently skipped. Live checks never run in CI.
