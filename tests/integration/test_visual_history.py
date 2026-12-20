import asyncio
import json
from copy import deepcopy
from datetime import UTC, datetime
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
from app.domain.aggregation import aggregate_observations
from app.providers.personal_billing.client import BillingClient
from app.providers.personal_billing.provider import PersonalBillingProvider
from app.providers.personal_billing.sync import BillingSynchronizer
from app.settings import AppSettings, ProviderId
from scripts.generate_demo_cards import ROOT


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
