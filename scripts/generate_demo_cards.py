"""Generate synthetic demos through real provider, storage, aggregation, and rendering code."""

import argparse
import asyncio
import html
import json
import os
import subprocess
import sys
from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

# Support the documented direct-script invocation without requiring an editable install.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.cards.renderer import render_card  # noqa: E402
from app.config.schema import OpenTelemetryConfig, OrganisationConfig, PersonalBillingConfig  # noqa: E402
from app.database.repository import ObservationRepository  # noqa: E402
from app.domain.aggregation import AggregatedStats, aggregate_observations  # noqa: E402
from app.domain.filters import HistoryFilters  # noqa: E402
from app.providers.capabilities import ProviderCapabilities  # noqa: E402
from app.providers.opentelemetry.provider import OpenTelemetryProvider  # noqa: E402
from app.providers.opentelemetry.sync import OpenTelemetrySynchronizer  # noqa: E402
from app.providers.organisation.client import OrganisationClient  # noqa: E402
from app.providers.organisation.provider import OrganisationProvider  # noqa: E402
from app.providers.organisation.sync import OrganisationSynchronizer  # noqa: E402
from app.providers.personal_billing.client import BillingClient  # noqa: E402
from app.providers.personal_billing.provider import PersonalBillingProvider  # noqa: E402
from app.providers.personal_billing.sync import BillingSynchronizer  # noqa: E402
from app.settings import AppSettings, ProviderId  # noqa: E402

CASES = ("normal", "empty", "zero-missing", "partial", "escaped", "stale", "history", "filtered")
DEMO_TOKEN = "synthetic-demo-token"
PREVIEW_FONT_CONFIG = ROOT / "scripts/fonts/fonts.conf"


def verify_preview_fonts() -> None:
    for family, filename in (
        ("Noto Sans", "NotoSans-Regular.ttf"),
        ("Noto Sans:style=Bold", "NotoSans-Bold.ttf"),
    ):
        result = subprocess.run(
            ["fc-match", "--format=%{file}", family],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "FONTCONFIG_FILE": str(PREVIEW_FONT_CONFIG)},
        )
        if result.stdout != str(PREVIEW_FONT_CONFIG.parent / filename):
            raise ValueError("Preview Noto Sans fonts unavailable; refusing fallback baselines")


def encode_fixture_json(value: object) -> str:
    """Preserve exact decimal JSON numbers when mocking GitHub's response bytes."""
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Fixture numbers must be finite")
        return str(value)
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise ValueError("Fixture object keys must be strings")
        return (
            "{"
            + ",".join(
                json.dumps(key) + ":" + encode_fixture_json(item) for key, item in value.items()
            )
            + "}"
        )
    if isinstance(value, list):
        return "[" + ",".join(encode_fixture_json(item) for item in value) + "]"
    if isinstance(value, float):
        raise ValueError("Fixture numbers must use exact decimal values")
    return json.dumps(value, allow_nan=False)


@dataclass(frozen=True)
class DemoCase:
    name: str
    stats: AggregatedStats
    capabilities: ProviderCapabilities
    partial: bool
    svg_paths: tuple[Path, ...]
    png_paths: tuple[Path, ...]


async def collect_case(
    fixture: dict, case: str, *, database_url: str | None = None
) -> tuple[AggregatedStats, ProviderCapabilities, bool]:
    reports = deepcopy(fixture["reports"])
    historical = {}
    filters = None
    now = datetime.fromisoformat(fixture["collected_at"])
    if case == "empty":
        for report in reports.values():
            report["usageItems"] = []
    elif case == "zero-missing":
        for report in reports.values():
            for item in report["usageItems"]:
                item["grossQuantity"] = 0
                item["netQuantity"] = None
                item.pop("tokenOutput", None)
    elif case == "escaped":
        for report in reports.values():
            for item in report["usageItems"]:
                item["model"] = 'Auto <Fusion> & "Model"'
    elif case == "stale":
        now -= timedelta(days=8)
    elif case in {"normal", "history", "filtered"}:
        for frame in fixture["history"]:
            for kind, base in reports.items():
                payload = deepcopy(base)
                payload["timePeriod"] = {"year": frame["year"], "month": frame["month"]}
                if kind == "ai_credit":
                    payload["usageItems"] = payload["usageItems"][:1]
                    payload["usageItems"][0]["tokenInput"] = frame["input"]
                    payload["usageItems"][0]["tokenOutput"] = frame["output"]
                    for field in (
                        "grossQuantity",
                        "discountQuantity",
                        "netQuantity",
                        "grossAmount",
                        "discountAmount",
                        "netAmount",
                    ):
                        if field in frame:
                            payload["usageItems"][0][field] = frame[field]
                historical[kind, frame["year"], frame["month"]] = payload
        if case == "history":
            for kind in reports:
                historical.pop((kind, 2026, 9), None)
    elif case != "partial":
        raise ValueError("Unknown demo case")

    if case == "filtered":
        filters = HistoryFilters.model_validate(
            {"exclude": [{"dimension": "sku", "values": ["Premium Requests"]}]}
        )

    username = fixture["username"]

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host != "api.github.com":
            raise ValueError("Unexpected external demo request")
        if request.url.path == "/user":
            return httpx.Response(200, json={"login": username})
        for report_type, payload in reports.items():
            if request.url.path == f"/users/{username}/settings/billing/{report_type}/usage":
                if case == "partial" and report_type == "premium_request":
                    return httpx.Response(404)
                if historical:
                    year, month = int(request.url.params["year"]), int(request.url.params["month"])
                    payload = historical.get(
                        (report_type, year, month),
                        {
                            "timePeriod": {"year": year, "month": month},
                            "user": username,
                            "usageItems": [],
                        },
                    )
                period = payload["timePeriod"]
                if dict(request.url.params) != {
                    "year": str(period["year"]),
                    "month": str(period["month"]),
                }:
                    raise ValueError("Demo request does not match fixture month")
                return httpx.Response(200, content=encode_fixture_json(payload).encode("utf-8"))
        raise ValueError("Unexpected demo endpoint")

    settings = AppSettings.model_validate(
        {
            "_env_file": None,
            "github_username": username,
            "github_token": DEMO_TOKEN,
            "data_provider": ProviderId.PERSONAL_BILLING,
        }
    )
    client = BillingClient(
        SecretStr(DEMO_TOKEN), transport=httpx.MockTransport(respond), max_retries=0
    )
    provider = PersonalBillingProvider(
        settings,
        PersonalBillingConfig(
            backfill_months=len(fixture["history"])
            if case in {"normal", "history", "filtered"}
            else 1
        ),
        client=client,
        clock=lambda: now,
    )
    try:

        async def run(database_url: str):
            config = Config(str(ROOT / "alembic.ini"))
            config.set_main_option("script_location", str(ROOT / "app/database/migrations"))
            config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
            command.upgrade(config, "head")
            engine = create_engine(database_url)
            try:
                result = await BillingSynchronizer(engine, provider).run(force=True)
                if result is None:
                    raise ValueError("Forced billing preview collection was skipped")
                capabilities = provider.get_capabilities()
                with Session(engine) as session:
                    rows = ObservationRepository(
                        session, ProviderId.PERSONAL_BILLING
                    ).list_observations()
                    stats = aggregate_observations(rows, capabilities, filters=filters)
                return stats, capabilities, result.partial
            finally:
                engine.dispose()

        if database_url is None:
            with TemporaryDirectory(prefix="copilot-demo-") as directory:
                url = f"sqlite:///{Path(directory) / 'demo.db'}"
                return await run(url)
        return await run(database_url)
    finally:
        await provider.aclose()


async def collect_organisation_case(fixture: dict, case: str):
    records = deepcopy(fixture["records"])
    now = datetime.fromisoformat(fixture["collected_at"])
    if case == "empty":
        records = []
    elif case == "zero-missing":
        for record in records:
            if record.get("user_login") == fixture["username"]:
                record["user_initiated_interaction_count"] = 0
                record["code_acceptance_activity_count"] = None
                record.get("totals_by_cli", {}).get("token_usage", {}).pop(
                    "output_tokens_sum", None
                )
    elif case == "stale":
        now -= timedelta(days=8)
        for record in records:
            record["day"] = (date.fromisoformat(record["day"]) - timedelta(days=8)).isoformat()
    scope, target = fixture["scope"], fixture["target"]
    prefix = "orgs" if scope == "organisation" else "enterprises"
    start, end = now.date() - timedelta(days=28), now.date() - timedelta(days=1)
    link = "https://reports.example.test/demo.ndjson?signature=synthetic-only"

    def api(request):
        assert request.url.path.startswith(f"/{prefix}/{target}/copilot/metrics/reports/users-")
        if case == "partial":
            return httpx.Response(403)
        if "day" in request.url.params:
            return httpx.Response(
                200, json={"report_day": request.url.params["day"], "download_links": [link]}
            )
        return httpx.Response(
            200,
            json={
                "report_start_day": start.isoformat(),
                "report_end_day": end.isoformat(),
                "download_links": [link],
            },
        )

    def download(request):
        assert "authorization" not in request.headers
        return httpx.Response(
            200,
            content=(
                "\n".join(encode_fixture_json(record) for record in records)
                + ("\n" if records else "")
            ).encode(),
        )

    settings = AppSettings.model_validate(
        {
            "_env_file": None,
            "data_provider": ProviderId.ORGANISATION,
            "github_username": fixture["username"],
            "github_token": DEMO_TOKEN,
            "github_organisation": target if scope == "organisation" else None,
            "github_enterprise": target if scope == "enterprise" else None,
        }
    )
    config = OrganisationConfig(
        scope=scope,
        backfill_days=28,
        max_days_per_sync=1,
        download_allowed_hosts=("reports.example.test",),
    )
    client = OrganisationClient(
        SecretStr(DEMO_TOKEN),
        download_allowed_hosts=config.download_allowed_hosts,
        transport=httpx.MockTransport(api),
        download_transport=httpx.MockTransport(download),
        max_retries=0,
    )
    provider = OrganisationProvider(settings, config, client=client, clock=lambda: now)
    try:
        with TemporaryDirectory(prefix="copilot-org-demo-") as directory:
            url = f"sqlite:///{Path(directory) / 'demo.db'}"
            migration = Config(str(ROOT / "alembic.ini"))
            migration.set_main_option("script_location", str(ROOT / "app/database/migrations"))
            migration.set_main_option("sqlalchemy.url", url)
            command.upgrade(migration, "head")
            engine = create_engine(url)
            try:
                result = await OrganisationSynchronizer(engine, provider).run(force=True)
                if result is None:
                    raise ValueError("Forced organization preview collection was skipped")
                capabilities = provider.get_capabilities()
                with Session(engine) as session:
                    rows = ObservationRepository(
                        session, ProviderId.ORGANISATION
                    ).list_observations()
                    stats = aggregate_observations(rows, capabilities)
                return stats, capabilities, result.partial
            finally:
                engine.dispose()
    finally:
        await provider.aclose()


async def collect_opentelemetry_case(fixture: dict, case: str = "normal"):
    events = deepcopy(fixture["events"])
    now = datetime.fromisoformat(fixture["collected_at"])
    username = fixture["username"]

    settings = AppSettings.model_validate(
        {
            "_env_file": None,
            "github_username": username,
            "data_provider": ProviderId.OPENTELEMETRY,
            "otel_ingest_token": DEMO_TOKEN,
        }
    )
    provider = OpenTelemetryProvider(
        settings,
        OpenTelemetryConfig(),
        clock=lambda: now,
    )
    try:
        with TemporaryDirectory(prefix="copilot-otel-demo-") as directory:
            url = f"sqlite:///{Path(directory) / 'demo.db'}"
            config = Config(str(ROOT / "alembic.ini"))
            config.set_main_option("script_location", str(ROOT / "app/database/migrations"))
            config.set_main_option("sqlalchemy.url", url)
            command.upgrade(config, "head")
            engine = create_engine(url)
            try:
                for event in events:
                    provider.ingest(event)
                synchronizer = OpenTelemetrySynchronizer(engine, provider)
                result = await synchronizer.run(force=True)
                capabilities = provider.get_capabilities()
                with Session(engine) as session:
                    rows = ObservationRepository(
                        session, ProviderId.OPENTELEMETRY
                    ).list_observations()
                    stats = aggregate_observations(rows, capabilities)
                return stats, capabilities, result.partial if result else False
            finally:
                engine.dispose()
    finally:
        await provider.aclose()


def generate_opentelemetry_demo(
    output_dir: Path, artifacts_dir: Path, **options
) -> tuple[DemoCase, ...]:
    options.setdefault("fixture_path", ROOT / "tests/fixtures/opentelemetry.json")
    options.setdefault("cases", ("normal",))
    return _generate_demo(output_dir, artifacts_dir, provider=ProviderId.OPENTELEMETRY, **options)


def _generate_demo(
    output_dir: Path,
    artifacts_dir: Path,
    *,
    fixture_path: Path = ROOT / "tests/fixtures/personal_billing.json",
    cases: tuple[str, ...] = CASES,
    baseline_dir: Path | None = None,
    provider: ProviderId = ProviderId.PERSONAL_BILLING,
) -> tuple[DemoCase, ...]:
    verify_preview_fonts()
    # Cairo initializes Fontconfig on first use; isolate previews from host font versions.
    os.environ["FONTCONFIG_FILE"] = str(PREVIEW_FONT_CONFIG)
    import cairosvg

    fixture = json.loads(fixture_path.read_text(encoding="utf-8"), parse_float=Decimal)
    output_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    results = []
    gallery = []
    manifest = []
    for case in cases:
        collector = (
            collect_case
            if provider == ProviderId.PERSONAL_BILLING
            else collect_organisation_case
            if provider == ProviderId.ORGANISATION
            else collect_opentelemetry_case
        )
        stats, capabilities, partial = asyncio.run(collector(fixture, case))
        variants = (
            [
                (theme, layout)
                for theme in ("dark", "light", "midnight")
                for layout in ("compact", "default", "full")
            ]
            if case == "normal"
            else [("dark", "default")]
        )
        svg_paths, png_paths = [], []
        for theme, layout in variants:
            username = (
                'demo <user> & "synthetic data"'
                if case == "escaped"
                else f"{fixture['username']} | DEMO DATA"
            )
            svg = render_card(
                stats,
                capabilities,
                username=username,
                theme=theme,
                layout=layout,
                partial=partial,
                stale=case == "stale",
            )
            if DEMO_TOKEN in svg:
                raise ValueError("Demo rendering exposed a credential")
            case_dir = artifacts_dir / provider.value / case
            case_dir.mkdir(parents=True, exist_ok=True)
            svg_path = case_dir / f"{theme}-{layout}.svg"
            png_path = case_dir / f"{theme}-{layout}.png"
            svg_path.write_text(svg, encoding="utf-8")
            cairosvg.svg2png(bytestring=svg.encode("utf-8"), write_to=str(png_path))
            svg_paths.append(svg_path)
            png_paths.append(png_path)
            snapshot_name = f"{provider.value}-{theme}-{layout}"
            if case == "normal" and baseline_dir is not None:
                baseline_dir.mkdir(parents=True, exist_ok=True)
                (baseline_dir / f"{snapshot_name}.svg").write_text(svg, encoding="utf-8")
                (baseline_dir / f"{snapshot_name}.png").write_bytes(png_path.read_bytes())
            if case == "normal" and theme == "dark" and layout == "default":
                filename = (
                    "personal-billing"
                    if provider == ProviderId.PERSONAL_BILLING
                    else "organisation"
                    if provider == ProviderId.ORGANISATION
                    else "opentelemetry"
                )
                (output_dir / f"{filename}.svg").write_text(svg, encoding="utf-8")
                if baseline_dir is not None:
                    baseline_dir.mkdir(parents=True, exist_ok=True)
                    (baseline_dir / f"{filename}.svg").write_text(svg, encoding="utf-8")
                    (baseline_dir / f"{filename}.png").write_bytes(png_path.read_bytes())
            label = f"{provider.value} / {case} / {theme} / {layout}"
            relative = png_path.relative_to(artifacts_dir).as_posix()
            gallery.append(
                f"<figure><figcaption>{html.escape(label)} "
                f"({'partial' if partial else 'collected'})</figcaption>"
                f'<a href="{html.escape(svg_path.relative_to(artifacts_dir).as_posix())}">SVG</a>'
                f'<img src="{html.escape(relative)}" alt="{html.escape(label)}"></figure>'
            )
            manifest.append(
                {
                    "provider": provider.value,
                    "case": case,
                    "theme": theme,
                    "layout": layout,
                    "partial": partial,
                    "svg": str(svg_path.relative_to(artifacts_dir)),
                    "png": relative,
                    "fixture_time": fixture["collected_at"],
                }
            )
        results.append(
            DemoCase(case, stats, capabilities, partial, tuple(svg_paths), tuple(png_paths))
        )
    gallery_html = (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        "<title>Copilot Stats synthetic previews</title><style>"
        "body{font:16px sans-serif;background:#e7e9ef;padding:24px;margin:auto;max-width:1000px}"
        "figure{margin:24px 0}figcaption{margin:8px 0}"
        "img{display:block;max-width:100%;margin:8px 0}"
        "</style><h1>Copilot Stats synthetic previews</h1>"
        "<p>Offline test data. Not live account activity. Each card uses its real provider "
        "interface, migrated storage, aggregation and SVG rendering.</p>"
        + "".join(gallery)
        + "</html>"
    )
    (artifacts_dir / "index.html").write_text(gallery_html, encoding="utf-8")
    (artifacts_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return tuple(results)


def generate_personal_demo(
    output_dir: Path, artifacts_dir: Path, **options
) -> tuple[DemoCase, ...]:
    return _generate_demo(output_dir, artifacts_dir, **options)


def generate_organisation_demo(
    output_dir: Path, artifacts_dir: Path, **options
) -> tuple[DemoCase, ...]:
    options.setdefault("fixture_path", ROOT / "tests/fixtures/organisation.json")
    options.setdefault("cases", tuple(case for case in CASES if case != "history"))
    return _generate_demo(output_dir, artifacts_dir, provider=ProviderId.ORGANISATION, **options)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate offline provider demo cards and previews."
    )
    parser.add_argument("--provider", choices=["all", *ProviderId], default="all")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "docs/demo")
    parser.add_argument(
        "--artifacts-dir", type=Path, default=ROOT / "agents/artifacts/provider-previews"
    )
    parser.add_argument(
        "--update-baselines", action="store_true", help="Explicitly replace test snapshots."
    )
    arguments = parser.parse_args()
    providers = (
        [ProviderId.PERSONAL_BILLING, ProviderId.ORGANISATION, ProviderId.OPENTELEMETRY]
        if arguments.provider == "all"
        else [arguments.provider]
    )

    total_cases = 0
    last_artifacts_dir = None
    for provider in providers:
        if provider == ProviderId.PERSONAL_BILLING:
            generator = generate_personal_demo
            artifacts_dir = arguments.artifacts_dir
        elif provider == ProviderId.ORGANISATION:
            generator = generate_organisation_demo
            artifacts_dir = arguments.artifacts_dir / "organisation-gallery"
        else:
            generator = generate_opentelemetry_demo
            artifacts_dir = arguments.artifacts_dir / "opentelemetry-gallery"

        baseline_dir = ROOT / "tests/snapshots/cards" if arguments.update_baselines else None
        try:
            cases = generator(
                arguments.output_dir,
                artifacts_dir,
                baseline_dir=baseline_dir,
            )
        except (ImportError, OSError, ValueError, subprocess.CalledProcessError):
            print(
                "Demo generation failed; install .[dev] and verify the "
                "synthetic fixture/rasterizer and Noto Sans fonts (fontconfig)."
            )
            return 1
        total_cases += sum(len(case.svg_paths) for case in cases)
        last_artifacts_dir = artifacts_dir

    print(f"Generated {total_cases} SVG/PNG previews.")
    print(f"Demos: {arguments.output_dir}")
    if last_artifacts_dir is None:
        raise ValueError("No provider preview gallery was generated")
    print(f"Gallery: {last_artifacts_dir / 'index.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
