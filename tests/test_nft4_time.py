from datetime import timedelta, timezone

import pytest

from helpers import SLOT_MINUTES, Api, book, db, iso, next_day, parse_dt, scalar, slot


@pytest.mark.usefixtures("stack")
class TestApiTime:
    def test_offset_is_converted_to_utc(self, multi_table_restaurant, guest):
        moscow = timezone(timedelta(hours=3))
        local = (
            slot(days=next_day())
            .astimezone(timezone.utc)
            .replace(hour=19)
            .replace(tzinfo=moscow)
        )
        resp = book(Api(guest.access), multi_table_restaurant.id, local.isoformat())
        assert resp.status_code == 201, resp.text
        starts = parse_dt(resp.json()["starts_at"])
        assert starts == local.astimezone(timezone.utc)
        assert starts.utcoffset() == timedelta(0), "Сервис должен отдавать время в UTC"

    def test_booking_duration_equals_slot_length(self, multi_table_restaurant, guest):
        resp = book(
            Api(guest.access),
            multi_table_restaurant.id,
            iso(slot(days=next_day(), hour=11)),
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert parse_dt(body["ends_at"]) - parse_dt(body["starts_at"]) == timedelta(
            minutes=SLOT_MINUTES
        )

    def test_database_stores_the_same_instant(self, multi_table_restaurant, guest):
        starts_at = iso(slot(days=next_day(), hour=9))
        resp = book(Api(guest.access), multi_table_restaurant.id, starts_at)
        assert resp.status_code == 201, resp.text
        with db("booking") as conn:
            stored = scalar(
                conn,
                "SELECT lower(period) FROM bookings WHERE id = %s",
                (resp.json()["id"],),
            )
        assert stored == parse_dt(starts_at)

    def test_time_without_timezone_is_rejected(self, multi_table_restaurant, guest):
        naive = slot(days=next_day()).strftime("%Y-%m-%dT%H:%M:%S")
        resp = book(Api(guest.access), multi_table_restaurant.id, naive)
        assert (
            resp.status_code == 422
        ), "Время без часового пояса неоднозначно и должно отклоняться"

    def test_catalog_validates_restaurant_timezone(self, admin_token):
        api = Api(admin_token)
        payload = {
            "name": "NFT-tz",
            "address": "ул. Тестовая, 2",
            "city": "Тест",
            "slot_minutes": 90,
            "booking_horizon_days": 30,
            "hours": [],
        }
        assert (
            api.post(
                "catalog",
                "/v1/restaurants",
                json={**payload, "timezone": "Mars/Phobos"},
            ).status_code
            == 422
        )
        assert (
            api.post(
                "catalog", "/v1/restaurants", json={**payload, "timezone": "Asia/Tokyo"}
            ).status_code
            == 201
        )
