import argparse
import asyncio

from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError

from app.config.loader import ConfigurationError, load_public_config
from app.config.schema import OpenTelemetryConfig, OrganisationConfig, PersonalBillingConfig
from app.providers.base import ProviderError
from app.providers.opentelemetry.provider import OpenTelemetryProvider
from app.providers.opentelemetry.sync import OpenTelemetrySynchronizer
from app.providers.organisation.provider import OrganisationProvider
from app.providers.organisation.sync import OrganisationSynchronizer
from app.providers.personal_billing.provider import PersonalBillingProvider
from app.providers.personal_billing.sync import BillingSynchronizer
from app.settings import ProviderId, load_settings


async def sync(force: bool) -> int:
    try:
        settings = load_settings()
        public = load_public_config(settings.config_path) if settings.config_path.exists() else None
        engine = create_engine(settings.database_url)
        if settings.data_provider == ProviderId.PERSONAL_BILLING:
            config = public.data_source.personal_billing if public else PersonalBillingConfig()
            provider = PersonalBillingProvider(settings, config)
            synchronizer = BillingSynchronizer(engine, provider)
        elif settings.data_provider == ProviderId.ORGANISATION:
            config = public.data_source.organisation if public else OrganisationConfig()
            provider = OrganisationProvider(settings, config)
            synchronizer = OrganisationSynchronizer(engine, provider)
        else:
            config = public.data_source.opentelemetry if public else OpenTelemetryConfig()
            provider = OpenTelemetryProvider(settings, config)
            synchronizer = OpenTelemetrySynchronizer(engine, provider)
        try:
            result = await synchronizer.run(force=force)
        finally:
            await provider.aclose()
            engine.dispose()
        if result is None:
            print("Synchronization skipped: configured interval has not elapsed.")
            return 0
        print(
            f"Synchronization {'partial' if result.partial else 'successful'}: "
            f"observations={len(result.observations)}, warnings={len(result.warnings)}"
        )
        return 2 if result.partial else 0
    except ProviderError as error:
        print(f"Synchronization failed: {error.code.value}")
    except (ValidationError, ConfigurationError):
        print("Synchronization failed: configuration_error")
    except SQLAlchemyError:
        print("Synchronization failed: database_error; apply alembic upgrade head first.")
    except (OSError, ValueError):
        print("Synchronization failed: configuration_error")
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Collect selected GitHub Copilot reports into local storage."
    )
    parser.add_argument(
        "--force", action="store_true", help="Ignore the installation sync interval."
    )
    arguments = parser.parse_args()
    return asyncio.run(sync(arguments.force))


if __name__ == "__main__":
    raise SystemExit(main())
