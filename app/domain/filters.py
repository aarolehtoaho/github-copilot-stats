"""Dimension filters applied at aggregation time without mutating stored observations."""

from collections.abc import Iterable
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.observations import DIMENSIONS, MetricObservation

ObservationInput = MetricObservation


class DimensionFilter(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    dimension: str
    values: tuple[str, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_rule(self) -> Self:
        if self.dimension not in DIMENSIONS:
            raise ValueError(f"Unsupported filter dimension: {self.dimension}")
        if len(set(self.values)) != len(self.values):
            raise ValueError("Filter values must be unique")
        if any(value == "" for value in self.values):
            raise ValueError("Filter values must not be empty")
        return self


class HistoryFilters(BaseModel):
    """Include allowlists and exclude denylists combined with logical AND.

    A missing dimension fails an include rule and passes an exclude rule, so
    allowlists cannot silently invent values for observations that lack them.
    Filters are evaluation-only: source observations remain unchanged.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    include: tuple[DimensionFilter, ...] = ()
    exclude: tuple[DimensionFilter, ...] = ()

    @property
    def active(self) -> bool:
        return bool(self.include or self.exclude)

    def matches(self, observation: ObservationInput) -> bool:
        for rule in self.include:
            if observation.dimensions.get(rule.dimension) not in rule.values:
                return False
        for rule in self.exclude:
            if observation.dimensions.get(rule.dimension) in rule.values:
                return False
        return True

    def filter(self, observations: Iterable[ObservationInput]) -> list[ObservationInput]:
        return [observation for observation in observations if self.matches(observation)]
