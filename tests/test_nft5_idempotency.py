import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from helpers import Api, book, db, iso, new_guest, next_day, safe_json, scalar, slot

pytestmark = pytest.mark.usefixtures("stack")


def test_repeated_request_with_same_key_returns_same_booking(
    multi_table_restaurant, guest
):
    api = Api(guest.access)
    starts_at, key = iso(slot(days=next_day(), hour=13)), str(uuid.uuid4())
    first = book(api, multi_table_restaurant.id, starts_at, key=key)
    second = book(api, multi_table_restaurant.id, starts_at, key=key)
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    assert second.json()["id"] == first.json()["id"]


def test_repeated_request_does_not_create_second_row(multi_table_restaurant, guest):
    api = Api(guest.access)
    key = str(uuid.uuid4())
    starts_at = iso(slot(days=next_day(), hour=15))
    for _ in range(3):
        assert (
            book(api, multi_table_restaurant.id, starts_at, key=key).status_code == 201
        )
    with db("booking") as conn:
        count = scalar(
            conn,
            "SELECT count(*) FROM bookings WHERE guest_id = %s AND idempotency_key = %s",
            (guest.id, key),
        )
    assert count == 1


def test_same_key_from_different_users_creates_different_bookings(
    multi_table_restaurant,
):
    key = str(uuid.uuid4())
    starts_at = iso(slot(days=next_day(), hour=16))
    a, b = new_guest(), new_guest()
    first = book(Api(a.access), multi_table_restaurant.id, starts_at, key=key)
    second = book(Api(b.access), multi_table_restaurant.id, starts_at, key=key)
    assert first.status_code == 201 and second.status_code == 201
    assert first.json()["id"] != second.json()["id"]


def test_parallel_requests_with_same_key_create_single_booking(
    multi_table_restaurant, guest
):
    key = str(uuid.uuid4())
    starts_at = iso(slot(days=next_day(), hour=17))
    barrier = threading.Barrier(10)

    def worker(_):
        api = Api(guest.access)
        barrier.wait(timeout=30)
        resp = book(api, multi_table_restaurant.id, starts_at, key=key)
        return resp.status_code, safe_json(resp)

    with ThreadPoolExecutor(10) as pool:
        list(pool.map(worker, range(10)))

    with db("booking") as conn:
        count = scalar(
            conn,
            "SELECT count(*) FROM bookings WHERE guest_id = %s AND idempotency_key = %s",
            (guest.id, key),
        )
    assert count == 1, f"Создано броней с одним ключом: {count}"


def test_parallel_requests_with_same_key_all_return_same_booking(
    multi_table_restaurant, guest
):
    key = str(uuid.uuid4())
    starts_at = iso(slot(days=next_day(), hour=18))
    barrier = threading.Barrier(10)

    def worker(_):
        api = Api(guest.access)
        barrier.wait(timeout=30)
        resp = book(api, multi_table_restaurant.id, starts_at, key=key)
        return resp.status_code, safe_json(resp)

    with ThreadPoolExecutor(10) as pool:
        results = list(pool.map(worker, range(10)))

    codes = sorted(code for code, _ in results)
    assert codes == [201] * 10, f"Коды ответов: {codes}"
    assert len({body["id"] for _, body in results}) == 1
