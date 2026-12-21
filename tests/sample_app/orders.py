"""Tiny order service that gives the plugin something to observe in its own test run."""
import logging
import time

from opentelemetry import metrics, trace
from opentelemetry.trace import StatusCode

logger = logging.getLogger("app.orders")
logger.setLevel(logging.INFO)

_tracer = trace.get_tracer("app.orders")
_meter = metrics.get_meter("app.orders")

_placed = _meter.create_counter(
    "orders.placed", unit="{order}", description="Orders processed, by outcome"
)
_duration = _meter.create_histogram(
    "orders.processing.duration", unit="s", description="Time spent processing an order"
)
_pending = _meter.create_up_down_counter(
    "orders.pending", unit="{order}", description="Orders accepted but not yet shipped"
)

REGIONS = {"us", "eu"}


def place_order(order_id: str, sku: str, qty: int, region: str) -> bool:
    """Accept an order. Returns False (and records it) when the order is rejected."""
    start = time.monotonic()
    with _tracer.start_as_current_span("orders.place") as span:
        span.set_attribute("order.id", order_id)
        span.set_attribute("order.region", region)
        ok = qty > 0 and region in REGIONS
        bucket = region if region in REGIONS else "other"  # never use raw input as a metric label
        if ok:
            _pending.add(1, {"region": bucket})
            logger.info("order placed", extra={"order_id": order_id})
        else:
            logger.warning("order rejected", extra={"order_id": order_id, "reason": "invalid"})
        _placed.add(1, {"status": "ok" if ok else "rejected", "region": bucket})
        _duration.record(time.monotonic() - start, {"status": "ok" if ok else "rejected"})
        span.set_status(StatusCode.OK)
        return ok


def ship_order(order_id: str, region: str) -> None:
    with _tracer.start_as_current_span("orders.ship") as span:
        span.set_attribute("order.id", order_id)
        _pending.add(-1, {"region": region if region in REGIONS else "other"})
        logger.info("order shipped", extra={"order_id": order_id})
        span.set_status(StatusCode.OK)
