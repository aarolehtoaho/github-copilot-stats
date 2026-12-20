import hashlib
import json
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from app.domain.observations import MetricObservation
from app.providers.base import ProviderError, ProviderErrorCode
from app.providers.organisation.client import API_VERSION, parse_day, validate_target
from app.settings import ProviderId

# Only explicitly verified totals; breakdowns and derived rates are intentionally ignored.
FIELDS = (
    ("ai_credits_used", "org.ai_credits.used", "credits"),
    ("user_initiated_interaction_count", "org.user_initiated_interactions", "count"),
    ("code_generation_activity_count", "org.code_generation_activity", "count"),
    ("code_acceptance_activity_count", "org.code_acceptance_activity", "count"),
    ("loc_added_sum", "org.loc.added", "lines"),
    ("loc_deleted_sum", "org.loc.deleted", "lines"),
    ("loc_suggested_to_add_sum", "org.loc.suggested_added", "lines"),
    ("loc_suggested_to_delete_sum", "org.loc.suggested_deleted", "lines"),
    ("pull_requests.total_created", "org.pull_requests.created", "count"),
    ("pull_requests.total_merged", "org.pull_requests.merged", "count"),
    ("pull_requests.total_reviewed", "org.pull_requests.reviewed", "count"),
    ("totals_by_cli.request_count", "org.cli.requests", "count"),
    ("totals_by_cli.session_count", "org.cli.sessions", "count"),
    ("totals_by_cli.token_usage.prompt_tokens_sum", "org.cli.tokens.input", "tokens"),
    ("totals_by_cli.token_usage.output_tokens_sum", "org.cli.tokens.output", "tokens"),
    ("totals_by_vscode_agent.session_count", "org.vscode_agent.sessions", "count"),
    ("totals_by_vscode_agent.total_user_messages", "org.vscode_agent.user_messages", "count"),
)


def normalize_records(
    records: list[dict],
    *,
    username: str,
    scope: str,
    target: str,
    start_day: date,
    end_day: date,
    observed_at: datetime,
) -> list[MetricObservation]:
    validate_target(scope, target)
    if not isinstance(username, str) or not username:
        raise ProviderError(ProviderErrorCode.CONFIGURATION) from None
    try:
        if (
            not isinstance(records, list)
            or type(start_day) is not date
            or type(end_day) is not date
            or start_day > end_day
        ):
            raise ValueError
        observations = []
        seen = {}
        for record in records:
            if not isinstance(record, dict):
                raise ValueError
            login = record.get("user_login")
            if not isinstance(login, str) or not login:
                raise ValueError
            # An authorised admin may query another user. Never persist other users' data.
            if login.casefold() != username.casefold():
                continue
            day = parse_day(record.get("day"))
            if not start_day <= day <= end_day:
                raise ValueError
            values = {}
            for path, metric, unit in FIELDS:
                value = record
                for component in path.split("."):
                    if value is None:
                        break
                    if not isinstance(value, dict):
                        raise ValueError
                    value = value.get(component)
                if value is None:
                    continue
                if unit == "credits":
                    if not isinstance(value, (int, Decimal)) or type(value) not in {int, Decimal}:
                        raise ValueError
                    value = Decimal(value)
                    if not value.is_finite() or value < 0:
                        raise ValueError
                elif type(value) is not int or value < 0:
                    raise ValueError
                values[metric] = (Decimal(value), unit)
            if day in seen:
                if seen[day] != values:
                    raise ValueError
                continue
            seen[day] = values
            identity = hashlib.sha256(
                json.dumps(
                    [username.casefold(), scope, target.casefold(), day.isoformat()],
                    separators=(",", ":"),
                    ensure_ascii=True,
                ).encode("ascii")
            ).hexdigest()
            for metric, (value, unit) in values.items():
                observations.append(
                    MetricObservation(
                        provider_id=ProviderId.ORGANISATION,
                        idempotency_key=identity,
                        metric_key=metric,
                        numeric_value=value,
                        unit=unit,
                        dimensions={"report_type": "users", "source_scope": scope},
                        period_start=datetime.combine(day, time.min, UTC),
                        period_end=datetime.combine(day + timedelta(days=1), time.min, UTC),
                        observed_at=observed_at,
                        metadata={
                            "source_type": "organisation",
                            "source_version": API_VERSION,
                            "report_type": "day",
                            "report_granularity": "day",
                        },
                    )
                )
        return observations
    except (ValueError, TypeError, OverflowError):
        raise ProviderError(ProviderErrorCode.INVALID_PAYLOAD) from None
