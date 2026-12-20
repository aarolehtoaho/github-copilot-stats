"""Bounded OTLP/HTTP JSON delta sums, not an unverified Copilot exporter contract."""

import json
import re
import zlib
from collections import deque
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database.models import ProviderState, SyncRun
from app.database.repository import ObservationRepository
from app.domain.observations import MetricObservation
from app.providers.base import ProviderError
from app.providers.opentelemetry.normalization import _ALLOWED_ATTRIBUTES, _METRIC_BY_EVENT_TYPE
from app.settings import ProviderId

router = APIRouter()
_UNITS = {
    "otel.model_requests": "requests",
    "otel.tokens.input": "tokens",
    "otel.tokens.output": "tokens",
    "otel.chat_messages": "count",
    "otel.agent_sessions": "count",
}


def _items(message, key):
    items = message.get(key, [])
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise ValueError
    return items


def parse_metrics(payload: dict, now: datetime, config) -> list[MetricObservation]:
    observations = []
    if not isinstance(payload, dict):
        raise ValueError
    for resource in _items(payload, "resourceMetrics"):
        device = None
        for attribute in _items(resource.get("resource", {}), "attributes"):
            if attribute.get("key") == "service.instance.id":
                device = attribute.get("value", {}).get("stringValue")
                if (
                    not isinstance(device, str)
                    or re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", device) is None
                ):
                    raise ValueError
        for scope in _items(resource, "scopeMetrics"):
            for metric in _items(scope, "metrics"):
                key = metric.get("name")
                if key not in _METRIC_BY_EVENT_TYPE.values():
                    raise ValueError
                unit = _UNITS[key]
                if metric.get("unit", unit) != unit:
                    raise ValueError
                # Cumulative counters and gauge snapshots cannot be summed as events.
                data = metric["sum"]
                if (
                    type(data.get("aggregationTemporality")) is not int
                    or data["aggregationTemporality"] != 1
                ):
                    raise ValueError
                for point in _items(data, "dataPoints"):
                    nano = point["timeUnixNano"]
                    if isinstance(nano, bool) or not re.fullmatch(r"[0-9]{1,20}", str(nano)):
                        raise ValueError
                    nano = int(nano)
                    if nano >= 2**64:
                        raise ValueError
                    timestamp = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(
                        microseconds=nano // 1000
                    )
                    if timestamp > now + timedelta(seconds=config.accepted_clock_skew_seconds):
                        raise ValueError
                    if config.retention_days and timestamp < now - timedelta(
                        days=config.retention_days
                    ):
                        raise ValueError
                    fields = [field for field in ("asInt", "asDouble") if field in point]
                    if len(fields) != 1 or isinstance(point[fields[0]], bool):
                        raise ValueError
                    value = Decimal(str(point[fields[0]]))
                    if fields[0] == "asInt" and (
                        re.fullmatch(r"-?[0-9]{1,20}", str(point[fields[0]])) is None
                        or not -(2**63) <= value < 2**63
                    ):
                        raise ValueError
                    if not value.is_finite() or value < 0:
                        raise ValueError
                    dimensions = {}
                    for attribute in _items(point, "attributes"):
                        name = attribute.get("key")
                        if name in _ALLOWED_ATTRIBUTES:
                            label = attribute.get("value", {}).get("stringValue")
                            if not isinstance(label, str) or len(label) > 128:
                                raise ValueError
                            dimensions[name] = label
                    start_nano = point.get("startTimeUnixNano")
                    if start_nano is not None:
                        if re.fullmatch(r"[0-9]{1,20}", str(start_nano)) is None:
                            raise ValueError
                        start_nano = int(start_nano)
                        if start_nano > nano:
                            raise ValueError
                    identity = (
                        key,
                        str(nano),
                        start_nano,
                        device,
                        sorted(dimensions.items()),
                    )
                    observations.append(
                        MetricObservation(
                            provider_id=ProviderId.OPENTELEMETRY,
                            metric_key=key,
                            unit=unit,
                            numeric_value=value,
                            dimensions=dimensions,
                            event_timestamp=timestamp,
                            observed_at=now,
                            device_id=device,
                            idempotency_key="otlp:" + sha256(repr(identity).encode()).hexdigest(),
                        )
                    )
    return observations


def persist_metrics(service, observations, now):
    with service.lock, Session(service.engine) as session, session.begin():
        repository = ObservationRepository(session, ProviderId.OPENTELEMETRY)
        for row in observations:
            repository.upsert(row)
        state = session.scalar(
            select(ProviderState).where(ProviderState.provider_id == ProviderId.OPENTELEMETRY)
        )
        if state is None:
            state = ProviderState(provider_id=ProviderId.OPENTELEMETRY, checkpoint={})
            session.add(state)
        state.enabled = state.selected = True
        state.last_attempt_at = state.last_success_at = now
        state.last_error_code = None
        session.add(
            SyncRun(
                provider_id=ProviderId.OPENTELEMETRY,
                started_at=now,
                completed_at=now,
                status="success",
                records_received=len(observations),
                records_written=len(observations),
                warnings_count=0,
            )
        )


@router.post("/metrics/otlp/v1/metrics")
async def ingest(request: Request):
    settings = request.app.state.settings
    config = request.app.state.public_config.data_source.opentelemetry
    if settings.data_provider != ProviderId.OPENTELEMETRY or not config.enabled:
        return JSONResponse({"message": "Not found"}, status_code=404)
    try:
        header = request.headers.get("authorization", "")
        scheme, _, token = header.partition(" ")
        request.app.state.provider.client.validate_ingest_token(
            token if scheme.casefold() == "bearer" else None
        )
    except ProviderError:
        return JSONResponse({"message": "Authentication required"}, status_code=401)
    service = request.app.state.stats_service
    with service.lock:
        if not hasattr(service, "ingest_requests"):
            service.ingest_requests = deque()
        timer = service.timer()
        while service.ingest_requests and service.ingest_requests[0] <= timer - 60:
            service.ingest_requests.popleft()
        if len(service.ingest_requests) >= config.requests_per_minute:
            return JSONResponse(
                {"message": "Rate limited"}, status_code=429, headers={"Retry-After": "60"}
            )
        service.ingest_requests.append(timer)
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        return JSONResponse({"message": "Use OTLP JSON"}, status_code=415)
    encoding = request.headers.get("content-encoding", "identity")
    if encoding not in {"identity", "gzip"}:
        return JSONResponse({"message": "Unsupported encoding"}, status_code=415)
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > config.max_payload_bytes:
            return JSONResponse({"message": "Payload too large"}, status_code=413)
    try:
        if encoding == "gzip":
            decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
            body = decoder.decompress(bytes(body), config.max_payload_bytes + 1)
            if len(body) > config.max_payload_bytes or decoder.unconsumed_tail:
                return JSONResponse({"message": "Payload too large"}, status_code=413)
            if not decoder.eof or decoder.unused_data:
                raise ValueError
        now = service.clock()
        observations = parse_metrics(json.loads(body, parse_float=Decimal), now, config)
        for row in observations:
            service.capabilities.validate_observation(row)
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        OverflowError,
        InvalidOperation,
        zlib.error,
    ):
        return JSONResponse({"message": "Invalid telemetry payload"}, status_code=400)
    try:
        await run_in_threadpool(persist_metrics, service, observations, now)
    except SQLAlchemyError:
        return JSONResponse({"message": "Storage unavailable"}, status_code=503)
    return JSONResponse({})
