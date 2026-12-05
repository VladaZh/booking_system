import importlib.util
import uuid

import pytest
import requests

from helpers import (
    ROOT,
    SERVICES,
    URLS,
    book_and_confirm,
    db,
    new_guest,
    rows,
    scalar,
)

OWN_TABLES = {
    "identity": {"users", "refresh_tokens"},
    "catalog": {"restaurants", "opening_hours", "dining_tables"},
    "booking": {"bookings", "tables_replica"},
    "notification": {"notifications", "users_replica", "restaurants_replica", "inbox"},
}
KEY_PATHS = {
    "identity": "/v1/auth/login",
    "catalog": "/v1/restaurants",
    "booking": "/v1/bookings",
    "notification": "/v1/notifications/my",
}


def load_events_module():
    pytest.importorskip("pydantic")
    path = ROOT / "notification_service" / "app" / "events.py"
    spec = importlib.util.spec_from_file_location("notification_events", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("service", SERVICES)
def test_each_service_has_its_own_migrations(service):
    base = ROOT / f"{service}_service"
    assert (base / "alembic.ini").exists()
    assert list(
        (base / "migrations" / "versions").glob("*.py")
    ), "У сервиса нет собственных миграций"


@pytest.mark.parametrize("service", SERVICES)
def test_each_service_has_its_own_dockerfile_and_requirements(service):
    base = ROOT / f"{service}_service"
    assert (base / "Dockerfile").exists() and (base / "requirements.txt").exists()


@pytest.mark.usefixtures("stack")
@pytest.mark.parametrize("service", list(OWN_TABLES))
def test_each_database_holds_only_its_own_tables(service):
    foreign = (
        set().union(*(t for s, t in OWN_TABLES.items() if s != service))
        - OWN_TABLES[service]
    )
    with db(service) as conn:
        tables = {
            t
            for (t,) in rows(
                conn,
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'",
            )
        }
    assert OWN_TABLES[service] <= tables
    assert not (
        tables & foreign
    ), f"В базе {service} есть чужие таблицы: {tables & foreign}"


@pytest.mark.usefixtures("stack")
@pytest.mark.parametrize("service", list(OWN_TABLES))
def test_no_foreign_keys_between_services(service):
    with db(service) as conn:
        referenced = {
            t
            for (t,) in rows(
                conn,
                """
            SELECT DISTINCT ccu.table_name FROM information_schema.table_constraints tc
            JOIN information_schema.constraint_column_usage ccu ON tc.constraint_name = ccu.constraint_name
            WHERE tc.constraint_type = 'FOREIGN KEY' AND tc.table_schema = 'public'""",
            )
        }
        own = {
            t
            for (t,) in rows(
                conn,
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'",
            )
        }
    assert referenced <= own


@pytest.mark.usefixtures("stack")
@pytest.mark.parametrize("service", SERVICES)
def test_openapi_contract_is_published(service):
    resp = requests.get(URLS[service] + "/openapi.json", timeout=10)
    assert resp.status_code == 200
    spec = resp.json()
    assert "openapi" in spec and KEY_PATHS[service] in spec["paths"]
    assert requests.get(URLS[service] + "/docs", timeout=10).status_code == 200


def test_consumer_ignores_unknown_event_fields():
    events = load_events_module()
    now = "2030-01-01T10:00:00+00:00"
    booking = {
        "booking_id": str(uuid.uuid4()),
        "restaurant_id": str(uuid.uuid4()),
        "guest_id": str(uuid.uuid4()),
        "party_size": 2,
        "status": "CONFIRMED",
        "starts_at": now,
        "ends_at": now,
        "new_field": "x",
        "v": 2,
    }
    user = {
        "user_id": str(uuid.uuid4()),
        "email": "a@example.com",
        "full_name": "A",
        "version": 1,
        "extra": [1],
    }
    restaurant = {
        "restaurant_id": str(uuid.uuid4()),
        "name": "R",
        "timezone": "UTC",
        "version": 1,
        "extra": {},
    }
    assert events.BookingEvent.model_validate(booking).party_size == 2
    assert events.UserEvent.model_validate(user).version == 1
    assert events.RestaurantEvent.model_validate(restaurant).name == "R"


def test_event_without_required_field_is_rejected():
    events = load_events_module()
    with pytest.raises(ValueError):
        events.UserEvent.model_validate(
            {"user_id": str(uuid.uuid4()), "email": "a@example.com"}
        )


@pytest.mark.usefixtures("stack")
def test_real_producer_events_match_consumer_contracts(multi_table_restaurant):
    events = load_events_module()
    guest = new_guest()
    booking_id = book_and_confirm(guest, multi_table_restaurant)

    with db("booking") as conn:
        payload = scalar(
            conn,
            "SELECT payload FROM outbox WHERE topic = 'booking.confirmed' "
            "AND payload->>'booking_id' = %s",
            (booking_id,),
        )
    assert payload, "Событие booking.confirmed не записано в outbox"
    assert events.BookingEvent.model_validate(payload).booking_id == uuid.UUID(
        booking_id
    )

    with db("identity") as conn:
        payload = scalar(
            conn,
            "SELECT payload FROM outbox WHERE topic = 'user.registered' "
            "AND payload->>'user_id' = %s",
            (guest.id,),
        )
    assert payload and events.UserEvent.model_validate(payload).email == guest.email

    with db("catalog") as conn:
        payload = scalar(
            conn,
            "SELECT payload FROM outbox WHERE topic = 'restaurant.changed' "
            "AND payload->>'restaurant_id' = %s ORDER BY id DESC LIMIT 1",
            (multi_table_restaurant.id,),
        )
        table_event = scalar(
            conn,
            "SELECT payload FROM outbox WHERE topic = 'table.changed' "
            "AND payload->>'restaurant_id' = %s LIMIT 1",
            (multi_table_restaurant.id,),
        )
    assert payload and events.RestaurantEvent.model_validate(payload).restaurant_id
    assert {"table_id", "restaurant_id", "capacity", "is_active", "version"} <= set(
        table_event
    )
