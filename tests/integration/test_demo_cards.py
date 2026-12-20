"""Synthetic fixtures use real collection, migrated storage, aggregation, and rendering."""

import asyncio
import json
import subprocess
from decimal import Decimal
from xml.etree import ElementTree

import pytest
from PIL import Image, ImageChops, ImageStat

from scripts.generate_demo_cards import (
    CASES,
    DEMO_TOKEN,
    ROOT,
    collect_case,
    collect_organisation_case,
    generate_organisation_demo,
    generate_personal_demo,
    verify_preview_fonts,
)


@pytest.mark.parametrize("missing", ["Noto Sans", "Noto Sans:style=Bold"])
def test_preview_fonts_reject_silent_fallback(monkeypatch, missing):
    def match(command, **kwargs):
        filename = "NotoSans-Bold.ttf" if command[-1].endswith("Bold") else "NotoSans-Regular.ttf"
        path = "/fallback.ttf" if command[-1] == missing else str(ROOT / "scripts/fonts" / filename)
        return subprocess.CompletedProcess(command, 0, stdout=path)

    monkeypatch.setattr("scripts.generate_demo_cards.subprocess.run", match)
    with pytest.raises(ValueError, match="refusing fallback"):
        verify_preview_fonts()


@pytest.fixture(scope="module")
def demos(tmp_path_factory):
    directory = tmp_path_factory.mktemp("demo-cards")
    output = directory / "docs/demo"
    artifacts = directory / "agents/artifacts/provider-previews"
    cases = generate_personal_demo(output, artifacts)
    return {case.name: case for case in cases}, output, artifacts


def test_demo_personal_billing(demos):
    cases, output, artifacts = demos
    values = {(row.metric_key, row.unit): row.value for row in cases["normal"].stats.totals}
    assert values["billing.ai_credits.gross_quantity", "credits"] == Decimal(600)
    assert values["billing.ai_credits.discount_quantity", "credits"] == Decimal(420)
    assert values["billing.ai_credits.net_quantity", "credits"] == Decimal(180)
    assert values["billing.amount.gross", "source_amount"] == Decimal(12)
    assert values["billing.amount.net", "source_amount"] == Decimal(6)
    assert values["billing.premium_requests.quantity", "requests"] == Decimal(30)
    assert values["tokens.input", "tokens"] == Decimal(29100)
    assert values["tokens.output", "tokens"] == Decimal(12100)
    assert not cases["normal"].partial
    assert (output / "personal-billing.svg").is_file()
    assert (artifacts / "index.html").is_file()


def test_fixture_decimal_precision_survives_transport_storage_and_aggregation():
    fixture = json.loads(
        (ROOT / "tests/fixtures/personal_billing.json").read_text(encoding="utf-8"),
        parse_float=Decimal,
    )
    fixture["history"][0]["grossAmount"] = Decimal("12345678901234567890.12345678901234567890")
    stats, _, _ = asyncio.run(collect_case(fixture, "normal"))
    total = next(row.value for row in stats.totals if row.metric_key == "billing.amount.gross")
    assert total == Decimal("12345678901234567900.12345678901234567890")


def test_demo_organisation(tmp_path):
    cases = generate_organisation_demo(tmp_path / "demo", tmp_path / "artifacts", cases=("normal",))
    stats = cases[0].stats
    values = {row.metric_key: row.value for row in stats.totals}
    assert values["org.user_initiated_interactions"] == 70
    assert values["org.cli.tokens.input"] == 41200
    assert values["org.cli.tokens.output"] == 15300
    assert (tmp_path / "demo/organisation.svg").is_file()
    assert (
        len(
            next(
                series.points
                for series in stats.series
                if series.metric_key == "org.cli.tokens.input"
            )
        )
        == 7
    )
    for path in cases[0].svg_paths:
        svg = path.read_text()
        assert "other-user" not in svg and "private_content" not in svg
        assert "synthetic-only" not in svg
        assert "Token history / daily" in svg


def test_enterprise_demo_exercises_separate_scope_interface():
    fixture = json.loads((ROOT / "tests/fixtures/organisation.json").read_text())
    fixture.update(scope="enterprise", target="demo-enterprise")
    stats, capabilities, partial = asyncio.run(collect_organisation_case(fixture, "normal"))
    assert not partial
    assert capabilities.provider_id.value == "organisation"
    assert (
        next(
            total.value
            for total in stats.totals
            if total.metric_key == "org.user_initiated_interactions"
        )
        == 70
    )


def test_history_demo_contains_gap_not_zero(demos):
    cases, _, _ = demos
    series = next(
        series for series in cases["history"].stats.series if series.metric_key == "tokens.input"
    )
    assert len(series.points) == 6
    assert series.points[2].value is None
    svg = cases["history"].svg_paths[0].read_text()
    bars = [
        node
        for node in ElementTree.fromstring(svg).iter()
        if node.get("data-metric") == "tokens.input"
    ]
    assert len(bars) == 5


@pytest.mark.parametrize("case", CASES)
def test_each_demo_case_produces_safe_valid_svg_and_raster_images(demos, case):
    cases, _, _ = demos
    result = cases[case]
    assert result.stats.provider_id.value == "personal_billing"
    assert len(result.svg_paths) == len(result.png_paths)
    for svg_path, png_path in zip(result.svg_paths, result.png_paths, strict=True):
        svg = svg_path.read_text(encoding="utf-8")
        root = ElementTree.fromstring(svg)
        assert root.tag == "{http://www.w3.org/2000/svg}svg"
        text = " ".join(root.itertext())
        assert "synthetic data" in text or "DEMO DATA" in text
        assert DEMO_TOKEN not in svg and "Authorization" not in svg
        assert "prompt" not in svg and "raw_payload" not in svg
        with Image.open(png_path) as image:
            assert image.format == "PNG"
            assert image.width > 0 and image.height > 0
            assert image.width == int(root.attrib["width"])
            assert image.height == int(root.attrib["height"])


def test_empty_zero_missing_and_partial_cases_are_not_faked(demos):
    cases, _, _ = demos
    assert cases["empty"].stats.totals == ()
    assert "No data collected" in cases["empty"].svg_paths[0].read_text(encoding="utf-8")
    values = {row.metric_key: row.value for row in cases["zero-missing"].stats.totals}
    assert values["billing.ai_credits.gross_quantity"] == 0
    assert "billing.ai_credits.net_quantity" not in values
    assert "tokens.output" not in values
    assert cases["partial"].partial
    assert all(
        not row.metric_key.startswith("billing.premium_requests.")
        for row in cases["partial"].stats.totals
    )
    assert cases["stale"].stats.last_updated_at < cases["normal"].stats.last_updated_at


def test_xml_sensitive_demo_label_is_escaped(demos):
    cases, _, _ = demos
    svg = cases["escaped"].svg_paths[0].read_text(encoding="utf-8")
    assert "&lt;user&gt;" in svg
    assert "<user>" not in svg
    assert 'demo <user> & "synthetic data"' in " ".join(ElementTree.fromstring(svg).itertext())


def test_manifest_and_gallery_label_every_case_and_variant(demos):
    _, _, artifacts = demos
    manifest = json.loads((artifacts / "manifest.json").read_text(encoding="utf-8"))
    assert len(manifest) == 16
    assert {entry["case"] for entry in manifest} == set(CASES)
    assert {entry["provider"] for entry in manifest} == {"personal_billing"}
    assert len([entry for entry in manifest if entry["case"] == "normal"]) == 9
    gallery = (artifacts / "index.html").read_text(encoding="utf-8")
    assert "Not live account activity" in gallery
    assert DEMO_TOKEN not in gallery
    assert all((artifacts / entry["svg"]).is_file() for entry in manifest)
    assert all((artifacts / entry["png"]).is_file() for entry in manifest)


def test_filtered_demo_case_excludes_premium_requests(demos):
    cases, _, _ = demos
    case = cases["filtered"]
    assert all(
        not total.metric_key.startswith("billing.premium_requests") for total in case.stats.totals
    )
    assert next(
        total.value for total in case.stats.totals if total.metric_key == "tokens.input"
    ) == Decimal("29100")
    assert "Premium requests" not in case.svg_paths[0].read_text(encoding="utf-8")


def test_personal_demo_matches_reviewable_svg_and_png_baselines(demos):
    cases, output, artifacts = demos
    expected_svg = ROOT / "tests/snapshots/cards/personal-billing.svg"
    expected_png = ROOT / "tests/snapshots/cards/personal-billing.png"
    actual_svg = output / "personal-billing.svg"
    actual_png = next(path for path in cases["normal"].png_paths if path.name == "dark-default.png")
    svg_matches = actual_svg.read_text(encoding="utf-8") == expected_svg.read_text(encoding="utf-8")
    with Image.open(actual_png) as actual_image, Image.open(expected_png) as expected_image:
        actual = actual_image.convert("RGB")
        expected = expected_image.convert("RGB")
        assert actual.size == expected.size
        diff = ImageChops.difference(actual, expected)
        # Small font rasterization differences across Linux distributions are acceptable.
        score = max(ImageStat.Stat(diff).rms)
        if score > 5 or not svg_matches:
            diff_dir = artifacts / "diffs"
            diff_dir.mkdir(exist_ok=True)
            actual.save(diff_dir / "actual.png")
            expected.save(diff_dir / "expected.png")
            diff.save(diff_dir / "diff.png")
            (diff_dir / "actual.svg").write_text(
                actual_svg.read_text(encoding="utf-8"), encoding="utf-8"
            )
            (diff_dir / "expected.svg").write_text(
                expected_svg.read_text(encoding="utf-8"), encoding="utf-8"
            )
        assert svg_matches, f"SVG snapshot mismatch: {artifacts / 'diffs'}"
        assert score <= 5, f"Visual regression: {artifacts / 'diffs'}"


def test_generator_does_not_silently_fake_unimplemented_providers(tmp_path, monkeypatch, capsys):
    from scripts.generate_demo_cards import main

    monkeypatch.setattr("sys.argv", ["generate_demo_cards.py", "--output-dir", str(tmp_path)])
    assert main() == 0
    assert "require the OpenTelemetry" not in capsys.readouterr().out
    assert tmp_path.is_dir()
    assert any(tmp_path.iterdir())
