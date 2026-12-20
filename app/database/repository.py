from collections.abc import Mapping
from datetime import datetime

from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.database.models import ObservationRow
from app.domain.observations import MetricObservation
from app.settings import ProviderId


class ObservationRepository:
    """Observation storage scoped to one provider; the caller owns the transaction.

    Accept domain schemas via model_dump() or their Python-mode mappings, and return
    ORM rows. Metadata is exposed as safe_metadata because SQLAlchemy reserves metadata.
    Validate every write through the observation envelope, including direct mappings.
    """

    def __init__(self, session: Session, provider_id: ProviderId | str):
        self.session = session
        self.provider_id = ProviderId(provider_id)

    def upsert(self, observation: MetricObservation | Mapping[str, object]) -> ObservationRow:
        data = dict(observation) if isinstance(observation, Mapping) else observation.model_dump()
        data = MetricObservation.model_validate(data).model_dump()
        if ProviderId(data["provider_id"]) != self.provider_id:
            raise ValueError("observation provider does not match repository provider")
        values = {
            "provider_id": self.provider_id,
            "metric_key": data["metric_key"],
            "idempotency_key": data["idempotency_key"],
            "numeric_value": data.get("numeric_value"),
            "structured_value": data.get("structured_value"),
            "unit": data["unit"],
            "dimensions_json": data.get("dimensions", {}),
            "period_start": data.get("period_start"),
            "period_end": data.get("period_end"),
            "event_timestamp": data.get("event_timestamp"),
            "source_record_id": data.get("source_record_id"),
            "observed_at": data["observed_at"],
            "source_updated_at": data.get("source_updated_at"),
            "device_id": data.get("device_id"),
            "metadata_json": data.get("metadata", {}),
        }
        dialect = self.session.get_bind().dialect.name
        if dialect not in {"sqlite", "postgresql"}:
            raise ValueError("Unsupported observation storage dialect")
        statement = (postgres_insert if dialect == "postgresql" else sqlite_insert)(
            ObservationRow
        ).values(**values)
        statement = statement.on_conflict_do_update(
            index_elements=["provider_id", "metric_key", "idempotency_key"],
            set_={
                key: statement.excluded[key]
                for key in values
                if key not in {"provider_id", "metric_key", "idempotency_key"}
            },
        ).returning(ObservationRow)
        return self.session.scalars(statement, execution_options={"populate_existing": True}).one()

    def list_observations(
        self,
        *,
        metric_key: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        dimensions: Mapping[str, str] | None = None,
        device_id: str | None = None,
    ) -> list[ObservationRow]:
        """Select events in [start, end) and intervals overlapping that UTC window.

        Whole intervals are returned, never prorated into invented daily observations.
        """
        if start is not None and end is not None and start >= end:
            raise ValueError("start must precede end")
        statement = select(ObservationRow).where(ObservationRow.provider_id == self.provider_id)
        if metric_key is not None:
            statement = statement.where(ObservationRow.metric_key == metric_key)
        if start is not None:
            statement = statement.where(
                or_(ObservationRow.event_timestamp >= start, ObservationRow.period_end > start)
            )
        if end is not None:
            statement = statement.where(
                or_(ObservationRow.event_timestamp < end, ObservationRow.period_start < end)
            )
        if dimensions:
            statement = statement.where(
                and_(
                    *(
                        ObservationRow.dimensions[key].as_string() == value
                        for key, value in dimensions.items()
                    )
                )
            )
        if device_id is not None:
            statement = statement.where(ObservationRow.device_id == device_id)
        return list(
            self.session.scalars(statement.order_by(ObservationRow.observed_at, ObservationRow.id))
        )
