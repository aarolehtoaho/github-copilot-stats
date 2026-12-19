from app.config.loader import ConfigurationError, load_public_config
from app.settings import load_settings


def main() -> int:
    settings = load_settings()
    if not settings.config_path.exists():
        print(f"Configuration file not found: {settings.config_path}")
        return 1

    try:
        config = load_public_config(settings.config_path)
    except ConfigurationError as exc:
        print(str(exc))
        return 1

    print(
        f"Valid configuration: provider={settings.data_provider.value}, "
        f"yaml_provider={config.data_source.provider.value}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
