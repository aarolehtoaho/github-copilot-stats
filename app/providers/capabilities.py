from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from app.domain.metrics import METRIC_REGISTRY, MetricRegistry
from app.domain.observations import DIMENSIONS, MetricObservation
from app.settings import ProviderId


class CollectionMode(StrEnum):
    POLLING = "polling"
    EVENT_DRIVEN = "event_driven"


class TimeGranularity(StrEnum):
    MONTH = "month"
    DAY = "day"
    EVENT = "event"


class ProviderCapabilities(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider_id: ProviderId
    display_name: str = Field(min_length=1)
    supported_metrics: frozenset[str] = frozenset()
    supported_dimensions: frozenset[str] = frozenset()
    time_granularities: frozenset[TimeGranularity] = Field(min_length=1)
    historical_backfill: bool
    collection_mode: CollectionMode
    source_history_limitations: tuple[str, ...] = ()

    def validate_metrics(self, registry: MetricRegistry = METRIC_REGISTRY) -> None:
        for key in self.supported_metrics:
            registry.get(key, self.provider_id)
        if not self.supported_dimensions <= DIMENSIONS:
            raise ValueError("Unsupported capability dimensions")
        if self.collection_mode == CollectionMode.EVENT_DRIVEN and self.historical_backfill:
            raise ValueError("Event streams cannot backfill pre-collection history")

    def validate_observation(
        self, observation: MetricObservation, registry: MetricRegistry = METRIC_REGISTRY
    ) -> None:
        if observation.provider_id != self.provider_id:
            raise ValueError("Observation belongs to another provider")
        if observation.metric_key not in self.supported_metrics:
            raise ValueError("Observation metric is not supported")
        definition = registry.get(observation.metric_key, self.provider_id)
        if definition.unit is not None and observation.unit != definition.unit:
            raise ValueError("Observation unit does not match metric definition")
        if not observation.dimensions.keys() <= self.supported_dimensions:
            raise ValueError("Observation dimensions are not supported")
        if observation.event_timestamp is not None:
            if TimeGranularity.EVENT not in self.time_granularities:
                raise ValueError("Event observations are not supported")
        elif not self.time_granularities & {TimeGranularity.DAY, TimeGranularity.MONTH}:
            raise ValueError("Period observations are not supported")
