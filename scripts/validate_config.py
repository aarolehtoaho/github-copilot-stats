import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config.loader import ConfigurationError, load_config  # noqa: E402
from app.settings import load_settings  # noqa: E402


def main() -> int:
    settings = load_settings()
    if settings.public_config_yaml is None and not settings.config_path.exists():
        print(f"Configuration file not found: {settings.config_path}")
        return 1

    try:
        config = load_config(settings)
    except ConfigurationError as exc:
        print(str(exc))
        return 1

    print(
        f"Valid configuration: provider={settings.selected_provider.value}, "
        f"yaml_provider={config.data_source.provider.value}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
