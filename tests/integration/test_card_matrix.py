"""All provider/theme/layout variants exercise the production source-to-card path."""

import pytest
from PIL import Image, ImageChops, ImageStat

from scripts.generate_demo_cards import (
    ROOT,
    generate_opentelemetry_demo,
    generate_organisation_demo,
    generate_personal_demo,
)


@pytest.fixture(
    scope="module",
    params=[
        ("personal_billing", generate_personal_demo),
        ("organisation", generate_organisation_demo),
        ("opentelemetry", generate_opentelemetry_demo),
    ],
)
def matrix(request, tmp_path_factory):
    provider, generator = request.param
    directory = tmp_path_factory.mktemp(provider)
    result = generator(directory / "demo", directory / "artifacts", cases=("normal",))[0]
    return provider, result, directory


@pytest.mark.parametrize("theme", ["dark", "light", "midnight"])
@pytest.mark.parametrize("layout", ["compact", "default", "full"])
def test_provider_theme_layout_baseline(matrix, theme, layout):
    provider, result, directory = matrix
    actual_svg = next(path for path in result.svg_paths if path.stem == f"{theme}-{layout}")
    actual_png = actual_svg.with_suffix(".png")
    name = f"{provider}-{theme}-{layout}"
    baseline = ROOT / "tests/snapshots/cards" / name
    svg_matches = actual_svg.read_text() == baseline.with_suffix(".svg").read_text()
    with Image.open(actual_png) as actual, Image.open(baseline.with_suffix(".png")) as expected:
        actual, expected = actual.convert("RGB"), expected.convert("RGB")
        same_size = actual.size == expected.size
        if not same_size:
            canvas = Image.new(
                "RGB", (max(actual.width, expected.width), max(actual.height, expected.height))
            )
            expanded_actual, expanded_expected = canvas.copy(), canvas.copy()
            expanded_actual.paste(actual, (0, 0))
            expanded_expected.paste(expected, (0, 0))
            actual, expected = expanded_actual, expanded_expected
        diff = ImageChops.difference(actual, expected)
        score = max(ImageStat.Stat(diff).rms)
        if not svg_matches or not same_size or score > 5:
            artifacts = directory / "artifacts/diffs" / name
            artifacts.mkdir(parents=True)
            actual.save(artifacts / "actual.png")
            expected.save(artifacts / "expected.png")
            diff.save(artifacts / "diff.png")
            (artifacts / "actual.svg").write_text(actual_svg.read_text())
            (artifacts / "expected.svg").write_text(baseline.with_suffix(".svg").read_text())
        assert svg_matches and same_size and score <= 5, f"Visual regression: {directory}"
