from google.protobuf import descriptor_pool as _descriptor_pool
from google.protobuf import symbol_database as _symbol_database
from google.protobuf.internal import builder as _builder

_sym_db = _symbol_database.Default()

DESCRIPTOR = _descriptor_pool.Default().AddSerializedFile(
    b'\n\rbooking.proto\x12\nbooking.v1"5\n\x18HasFutureBookingsRequest\x12\x19\n\x08table_id\x18\x01 \x01(\tR\x07tableId"a\n\x19HasFutureBookingsResponse\x12.\n\x13has_future_bookings\x18\x01 \x01(\x08R\x11hasFutureBookings\x12\x14\n\x05count\x18\x02 \x01(\x05R\x05count2s\n\x0fBookingInternal\x12`\n\x11HasFutureBookings\x12$.booking.v1.HasFutureBookingsRequest\x1a%.booking.v1.HasFutureBookingsResponseb\x06proto3'
)

_globals = globals()
_builder.BuildMessageAndEnumDescriptors(DESCRIPTOR, _globals)
_builder.BuildTopDescriptorsAndMessages(DESCRIPTOR, "booking_pb2", _globals)
