from collections.abc import Callable, Mapping

from app.config.schema import OpenTelemetryConfig, OrganisationConfig, PersonalBillingConfig
from app.providers.base import Provider, ProviderError, ProviderErrorCode
from app.settings import AppSettings, ProviderId

ProviderFactory = Callable[[AppSettings], Provider]


class ProviderRegistry:
    def __init__(self, factories: Mapping[ProviderId, ProviderFactory]) -> None:
        self._factories = {ProviderId(key): factory for key, factory in factories.items()}

    def create(self, settings: AppSettings) -> Provider:
        factory = self._factories.get(settings.selected_provider)
        if factory is None:
            raise ProviderError(ProviderErrorCode.UNSUPPORTED)
        provider = factory(settings)
        if not isinstance(provider, Provider):
            raise ProviderError(ProviderErrorCode.CONFIGURATION)
        capabilities = provider.get_capabilities()
        if capabilities.provider_id != settings.data_provider:
            raise ProviderError(ProviderErrorCode.CONFIGURATION)
        try:
            capabilities.validate_metrics()
        except ValueError:
            raise ProviderError(ProviderErrorCode.CONFIGURATION) from None
        return provider

    async def initialize(self, settings: AppSettings) -> Provider:
        provider = self.create(settings)
        await provider.validate_configuration()
        return provider


def create_provider_registry(
    config: PersonalBillingConfig | None = None,
    organisation_config: OrganisationConfig | None = None,
    opentelemetry_config: OpenTelemetryConfig | None = None,
) -> ProviderRegistry:
    # Adapter imports stay lazy so inactive providers have no setup or network side effects.
    from app.providers.opentelemetry.provider import OpenTelemetryProvider
    from app.providers.organisation.provider import OrganisationProvider
    from app.providers.personal_billing.provider import PersonalBillingProvider

    return ProviderRegistry(
        {
            ProviderId.PERSONAL_BILLING: lambda settings: PersonalBillingProvider(settings, config),
            ProviderId.ORGANISATION: lambda settings: OrganisationProvider(
                settings, organisation_config
            ),
            ProviderId.OPENTELEMETRY: lambda settings: OpenTelemetryProvider(
                settings, opentelemetry_config
            ),
        }
    )
