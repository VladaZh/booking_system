import logging
import uuid

import grpc

from . import booking_pb2
from .errors import ServiceUnavailable

log = logging.getLogger("catalog.booking_client")

METHOD = "/booking.v1.BookingInternal/HasFutureBookings"


class BookingClient:
    def __init__(self, target: str, timeout: float):
        self.timeout = timeout
        self._channel = grpc.aio.insecure_channel(target)
        self._has_future = self._channel.unary_unary(
            METHOD,
            request_serializer=booking_pb2.HasFutureBookingsRequest.SerializeToString,
            response_deserializer=booking_pb2.HasFutureBookingsResponse.FromString,
        )

    async def count_future_bookings(self, table_id: uuid.UUID) -> int:
        try:
            response = await self._has_future(
                booking_pb2.HasFutureBookingsRequest(table_id=str(table_id)),
                timeout=self.timeout,
            )
        except grpc.aio.AioRpcError as e:
            log.warning("booking gRPC call failed: %s", e.code())
            raise ServiceUnavailable(
                "Не удалось проверить брони на этом столе, повторите позже"
            ) from e
        return response.count

    async def close(self) -> None:
        await self._channel.close()
