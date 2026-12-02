import uuid
from datetime import datetime, timezone

import grpc
from sqlalchemy import func, or_, select

from app import booking_pb2
from app.db import SessionFactory
from app.domain import ACTIVE_STATUSES, BookingStatus
from app.models import Booking

SERVICE_NAME = "booking.v1.BookingInternal"


async def count_future_bookings(table_id: uuid.UUID) -> int:
    now = datetime.now(timezone.utc)
    async with SessionFactory() as session:
        query = (
            select(func.count())
            .select_from(Booking)
            .where(
                Booking.table_id == table_id,
                Booking.status.in_([s.value for s in ACTIVE_STATUSES]),
                func.upper(Booking.period) > now,
                or_(
                    Booking.status != BookingStatus.PENDING.value,
                    Booking.expires_at > now,
                ),
            )
        )
        return await session.scalar(query) or 0


async def has_future_bookings(request, context):
    try:
        table_id = uuid.UUID(request.table_id)
    except ValueError:
        await context.abort(
            grpc.StatusCode.INVALID_ARGUMENT, "table_id должен быть UUID"
        )
    count = await count_future_bookings(table_id)
    return booking_pb2.HasFutureBookingsResponse(
        has_future_bookings=count > 0, count=count
    )


def build_server(port: int) -> grpc.aio.Server:
    server = grpc.aio.server()
    handlers = {
        "HasFutureBookings": grpc.unary_unary_rpc_method_handler(
            has_future_bookings,
            request_deserializer=booking_pb2.HasFutureBookingsRequest.FromString,
            response_serializer=booking_pb2.HasFutureBookingsResponse.SerializeToString,
        )
    }
    server.add_generic_rpc_handlers(
        (grpc.method_handlers_generic_handler(SERVICE_NAME, handlers),)
    )
    server.add_insecure_port(f"[::]:{port}")
    return server
