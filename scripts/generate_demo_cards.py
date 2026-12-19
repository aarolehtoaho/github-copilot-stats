"""Generate synthetic demos through real provider, storage, aggregation, and rendering code."""

import argparse
import asyncio
import html
import json
import sys
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

# Support the documented direct-script invocation without requiring an editable install.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.cards.renderer import render_card  # noqa: E402
from app.config.schema import PersonalBillingConfig  # noqa: E402
from app.database.repository import ObservationRepository  # noqa: E402
from app.domain.aggregation import AggregatedStats, aggregate_observations  # noqa: E402
from app.providers.capabilities import ProviderCapabilities  # noqa: E402
from app.providers.personal_billing.client import BillingClient  # noqa: E402
from app.providers.personal_billing.provider import PersonalBillingProvider  # noqa: E402
from app.providers.personal_billing.sync import BillingSynchronizer  # noqa: E402
from app.settings import AppSettings, ProviderId  # noqa: E402

CASES = ("normal", "empty", "zero-missing", "partial", "escaped", "stale")
DEMO_TOKEN = "synthetic-demo-token"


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
    fixture: dict, case: str
) -> tuple[AggregatedStats, ProviderCapabilities, bool]:
    reports = deepcopy(fixture["reports"])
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
    elif case not in {"normal", "partial"}:
        raise ValueError("Unknown demo case")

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
                period = payload["timePeriod"]
                if dict(request.url.params) != {
                    "year": str(period["year"]),
                    "month": str(period["month"]),
                }:
                    raise ValueError("Demo request does not match fixture month")
                return httpx.Response(200, content=encode_fixture_json(payload).encode("utf-8"))
        raise ValueError("Unexpected demo endpoint")

    settings = AppSettings(
        _env_file=None,
        github_username=username,
        github_token=DEMO_TOKEN,
        data_provider=ProviderId.PERSONAL_BILLING,
    )
    client = BillingClient(
        settings.github_token, transport=httpx.MockTransport(respond), max_retries=0
    )
    provider = PersonalBillingProvider(
        settings, PersonalBillingConfig(backfill_months=1), client=client, clock=lambda: now
    )
    try:
        with TemporaryDirectory(prefix="copilot-demo-") as directory:
            url = f"sqlite:///{Path(directory) / 'demo.db'}"
            config = Config(str(ROOT / "alembic.ini"))
            config.set_main_option("script_location", str(ROOT / "app/database/migrations"))
            config.set_main_option("sqlalchemy.url", url)
            command.upgrade(config, "head")
            engine = create_engine(url)
            try:
                result = await BillingSynchronizer(engine, provider).run(force=True)
                capabilities = provider.get_capabilities()
                with Session(engine) as session:
                    rows = ObservationRepository(
                        session, ProviderId.PERSONAL_BILLING
                    ).list_observations()
                    stats = aggregate_observations(rows, capabilities)
                return stats, capabilities, result.partial
            finally:
                engine.dispose()
    finally:
        await provider.aclose()


def generate_personal_demo(
    output_dir: Path,
    artifacts_dir: Path,
    *,
    fixture_path: Path = ROOT / "tests/fixtures/personal_billing.json",
    cases: tuple[str, ...] = CASES,
    baseline_dir: Path | None = None,
) -> tuple[DemoCase, ...]:
    import cairosvg

    fixture = json.loads(fixture_path.read_text(encoding="utf-8"), parse_float=Decimal)
    output_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    results = []
    gallery = []
    manifest = []
    for case in cases:
        stats, capabilities, partial = asyncio.run(collect_case(fixture, case))
        variants = (
            [
                (theme, layout)
                for theme in ("dark", "light")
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
            svg = render_card(stats, capabilities, username=username, theme=theme, layout=layout)
            if DEMO_TOKEN in svg:
                raise ValueError("Demo rendering exposed a credential")
            case_dir = artifacts_dir / "personal_billing" / case
            case_dir.mkdir(parents=True, exist_ok=True)
            svg_path = case_dir / f"{theme}-{layout}.svg"
            png_path = case_dir / f"{theme}-{layout}.png"
            svg_path.write_text(svg, encoding="utf-8")
            cairosvg.svg2png(bytestring=svg.encode("utf-8"), write_to=str(png_path))
            svg_paths.append(svg_path)
            png_paths.append(png_path)
            if case == "normal" and theme == "dark" and layout == "default":
                (output_dir / "personal-billing.svg").write_text(svg, encoding="utf-8")
                if baseline_dir is not None:
                    baseline_dir.mkdir(parents=True, exist_ok=True)
                    (baseline_dir / "personal-billing.svg").write_text(svg, encoding="utf-8")
                    (baseline_dir / "personal-billing.png").write_bytes(png_path.read_bytes())
            label = f"personal_billing / {case} / {theme} / {layout}"
            relative = png_path.relative_to(artifacts_dir).as_posix()
            gallery.append(
                f"<figure><figcaption>{html.escape(label)} "
                f"({'partial' if partial else 'collected'})</figcaption>"
                f'<a href="{html.escape(svg_path.relative_to(artifacts_dir).as_posix())}">SVG</a>'
                f'<img src="{html.escape(relative)}" alt="{html.escape(label)}"></figure>'
            )
            manifest.append(
                {
                    "provider": "personal_billing",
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
        "<p>Offline test data. Not live account activity. Organization and telemetry adapters "
        "are not implemented and are not represented by fake demo cards.</p>"
        + "".join(gallery)
        + "</html>"
    )
    (artifacts_dir / "index.html").write_text(gallery_html, encoding="utf-8")
    (artifacts_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return tuple(results)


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
    if arguments.provider != ProviderId.PERSONAL_BILLING:
        print("Full three-provider demos require organization and OpenTelemetry implementations.")
        print("Generate the implemented provider with --provider personal_billing.")
        return 1
    try:
        cases = generate_personal_demo(
            arguments.output_dir,
            arguments.artifacts_dir,
            baseline_dir=ROOT / "tests/snapshots/cards" if arguments.update_baselines else None,
        )
    except (ImportError, OSError, ValueError):
        print("Demo generation failed; install .[dev] and verify the synthetic fixture/rasterizer.")
        return 1
    print(
        f"Generated {sum(len(case.svg_paths) for case in cases)} personal billing SVG/PNG previews."
    )
    print(f"Demo: {arguments.output_dir / 'personal-billing.svg'}")
    print(f"Gallery: {arguments.artifacts_dir / 'index.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
