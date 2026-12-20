import asyncio
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from xml.etree import ElementTree

import httpx
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.cards.renderer import render_card
from app.config.schema import PersonalBillingConfig
from app.database.repository import ObservationRepository
from app.domain.aggregation import aggregate_for_period, aggregate_observations
from app.domain.filters import HistoryFilters
from app.providers.personal_billing.client import BillingClient
from app.providers.personal_billing.provider import PersonalBillingProvider
from app.providers.personal_billing.sync import BillingSynchronizer
from app.settings import AppSettings, ProviderId
from scripts.generate_demo_cards import ROOT, collect_case, collect_opentelemetry_case


def test_token_history_survives_restarts_and_revisions_without_inventing_periods(tmp_path):
    fixture = json.loads((ROOT / "tests/fixtures/personal_billing.json").read_text())
    url = f"sqlite:///{tmp_path / 'persistent-history.db'}"
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "app/database/migrations"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")
    settings = AppSettings(
        _env_file=None,
        github_username=fixture["username"],
        github_token="synthetic-only",
        data_provider=ProviderId.PERSONAL_BILLING,
    )

    async def collect(month, input_count, output_count, day=19):
        now = datetime(2026, month, day, tzinfo=UTC)
        payload = deepcopy(fixture["reports"]["ai_credit"])
        payload["timePeriod"] = {"year": 2026, "month": month}
        payload["usageItems"] = payload["usageItems"][:1]
        payload["usageItems"][0].update(tokenInput=input_count, tokenOutput=output_count)

        def respond(request):
            if request.url.path == "/user":
                return httpx.Response(200, json={"login": fixture["username"]})
            assert dict(request.url.params) == {"year": "2026", "month": str(month)}
            return httpx.Response(200, json=payload)

        client = BillingClient(
            settings.github_token, transport=httpx.MockTransport(respond), max_retries=0
        )
        provider = PersonalBillingProvider(
            settings,
            PersonalBillingConfig(backfill_months=1, include_premium_requests=False),
            client=client,
            clock=lambda: now,
        )
        engine = create_engine(url)
        try:
            await BillingSynchronizer(engine, provider).run(force=True)
            return provider.get_capabilities()
        finally:
            engine.dispose()
            await client.aclose()

    asyncio.run(collect(10, 700, 200))
    capabilities = asyncio.run(collect(12, 1800, 900))
    engine = create_engine(url)
    with Session(engine) as session:
        rows = ObservationRepository(session, ProviderId.PERSONAL_BILLING).list_observations()
        assert {row.period_start.month for row in rows} == {10, 12}
        stats = aggregate_observations(rows, capabilities)
        original_id = next(
            row.id
            for row in rows
            if row.metric_key == "tokens.input" and row.period_start.month == 12
        )
    engine.dispose()
    series = next(series for series in stats.series if series.metric_key == "tokens.input")
    assert [point.value for point in series.points] == [Decimal(700), None, Decimal(1800)]
    svg = render_card(stats, capabilities, username="demo-user")
    bars = [
        node
        for node in ElementTree.fromstring(svg).iter()
        if node.get("data-metric") == "tokens.input"
    ]
    assert {node.get("data-value") for node in bars} == {"700", "1800"}
    assert not any("2026-11" in node.get("data-period", "") for node in bars)
    asyncio.run(collect(12, 900, 400, day=20))
    engine = create_engine(url)
    with Session(engine) as session:
        rows = ObservationRepository(session, ProviderId.PERSONAL_BILLING).list_observations()
        stats = aggregate_observations(rows, capabilities)
        revised = next(
            row for row in rows if row.metric_key == "tokens.input" and row.period_start.month == 12
        )
        assert revised.id == original_id
    engine.dispose()
    assert next(total.value for total in stats.totals if total.metric_key == "tokens.input") == 1600
    assert [
        point.value
        for point in next(
            series for series in stats.series if series.metric_key == "tokens.input"
        ).points
    ] == [700, None, 900]


def test_history_interval_selection_and_filters_use_persisted_rows(tmp_path):
    fixture = json.loads((ROOT / "tests/fixtures/personal_billing.json").read_text())
    url = f"sqlite:///{tmp_path / 'history.db'}"
    _, capabilities, _ = asyncio.run(collect_case(fixture, "history", database_url=url))
    engine = create_engine(url)
    try:
        with Session(engine) as session:
            rows = ObservationRepository(session, ProviderId.PERSONAL_BILLING).list_observations()
        now = datetime.fromisoformat(fixture["collected_at"])

        narrow = aggregate_for_period(rows, capabilities, period=30, now=now)
        assert next(
            total.value for total in narrow.totals if total.metric_key == "tokens.input"
        ) == Decimal("12500")

        long_window = aggregate_for_period(rows, capabilities, period=90, now=now)
        series = next(item for item in long_window.series if item.metric_key == "tokens.input")
        assert series.points[0].period_start == datetime(2026, 10, 1, tzinfo=UTC)
        assert [point.value for point in series.points] == [
            Decimal("6200"),
            Decimal("4700"),
            Decimal("7800"),
        ]

        all_window = aggregate_for_period(rows, capabilities, period="all", now=now)
        all_series = next(item for item in all_window.series if item.metric_key == "tokens.input")
        assert [point.value for point in all_series.points] == [
            Decimal("2800"),
            Decimal("4100"),
            None,
            Decimal("6200"),
            Decimal("4700"),
            Decimal("7800"),
        ]

        filters = HistoryFilters.model_validate(
            {"exclude": [{"dimension": "sku", "values": ["Premium Requests"]}]}
        )
        filtered = aggregate_for_period(rows, capabilities, period="all", now=now, filters=filters)
        assert all(
            total.metric_key != "billing.premium_requests.quantity" for total in filtered.totals
        )
        assert next(
            total.value for total in filtered.totals if total.metric_key == "tokens.input"
        ) == Decimal("25600")
        svg = render_card(filtered, capabilities, username="demo-user")
        assert "Premium requests" not in svg

        unfiltered = aggregate_for_period(rows, capabilities, period="all", now=now)
        assert next(
            total.value
            for total in unfiltered.totals
            if total.metric_key == "billing.premium_requests.quantity"
        ) == Decimal("25")
    finally:
        engine.dispose()


def test_opentelemetry_ingestion_renders_daily_token_series():
    fixture = json.loads((ROOT / "tests/fixtures/opentelemetry.json").read_text())
    stats, capabilities, _ = asyncio.run(collect_opentelemetry_case(fixture))
    series = next(item for item in stats.series if item.metric_key == "otel.tokens.input")
    assert len(series.points) == 7
    assert all(
        point.period_end == point.period_start + timedelta(days=1) for point in series.points
    )
    svg = render_card(stats, capabilities, username="demo-user")
    assert "Token history / daily" in svg
    bars = [
        node
        for node in ElementTree.fromstring(svg).iter()
        if node.get("data-metric") == "otel.tokens.input"
    ]
    assert len(bars) == 7
    full = render_card(stats, capabilities, username="demo-user", layout="full")
    assert "First collected:" in full and "Last collected:" in full
