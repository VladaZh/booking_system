import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from helpers import (
    ACTIVE_STATUSES,
    SLOT_MINUTES,
    Api,
    book,
    db,
    iso,
    new_guest,
    next_day,
    parse_dt,
    safe_json,
    scalar,
    slot,
)

pytestmark = pytest.mark.usefixtures("stack")
PARALLEL = 20


@pytest.fixture(scope="module")
def parallel_result(single_table_restaurant, guests20):
    restaurant = single_table_restaurant
    starts_at = iso(slot(days=next_day(), hour=19))
    barrier = threading.Barrier(PARALLEL)

    def worker(guest):
        api = Api(guest.access)
        barrier.wait(timeout=60)
        resp = book(api, restaurant.id, starts_at, key=str(uuid.uuid4()))
        return resp.status_code, safe_json(resp)

    with ThreadPoolExecutor(PARALLEL) as pool:
        results = list(pool.map(worker, guests20))
    return {"results": results, "starts_at": starts_at, "restaurant": restaurant}


def test_exactly_one_of_parallel_requests_succeeds(parallel_result):
    codes = [code for code, _ in parallel_result["results"]]
    assert (
        codes.count(201) == 1
    ), f"Успешных броней должно быть ровно одна, коды ответов: {sorted(codes)}"


def test_all_other_parallel_requests_get_conflict(parallel_result):
    codes = sorted(code for code, _ in parallel_result["results"] if code != 201)
    assert codes == [409] * (PARALLEL - 1), f"Коды остальных ответов: {codes}"


def test_database_holds_single_active_booking_for_slot(parallel_result):
    winner = next(body for code, body in parallel_result["results"] if code == 201)
    with db("booking") as conn:
        count = scalar(
            conn,
            "SELECT count(*) FROM bookings WHERE table_id = %s AND status = ANY(%s) "
            "AND period && tstzrange(%s::timestamptz, %s::timestamptz, '[)')",
            (
                winner["table_id"],
                list(ACTIVE_STATUSES),
                winner["starts_at"],
                winner["ends_at"],
            ),
        )
    assert count == 1


def test_database_itself_rejects_overlapping_booking(parallel_result):
    psycopg = pytest.importorskip("psycopg")
    winner = next(body for code, body in parallel_result["results"] if code == 201)
    start, end = parse_dt(winner["starts_at"]), parse_dt(winner["ends_at"])
    insert = (
        "INSERT INTO bookings (id, restaurant_id, table_id, guest_id, party_size, period, status) "
        "VALUES (%s, %s, %s, %s, 2, tstzrange(%s::timestamptz, %s::timestamptz, '[)'), 'CONFIRMED')"
    )

    def params(a, b):
        return (
            str(uuid.uuid4()),
            winner["restaurant_id"],
            winner["table_id"],
            str(uuid.uuid4()),
            a,
            b,
        )

    with db("booking") as conn:
        with pytest.raises(psycopg.errors.ExclusionViolation):
            with conn.cursor() as cur:
                cur.execute(
                    insert,
                    params(start + timedelta(minutes=30), end + timedelta(minutes=30)),
                )
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute(insert, params(end, end + timedelta(minutes=SLOT_MINUTES)))
        conn.rollback()


def test_cancelled_booking_frees_the_slot(single_table_restaurant):
    restaurant = single_table_restaurant
    first, second = new_guest(), new_guest()
    starts_at = iso(slot(days=next_day(), hour=14))

    created = book(Api(first.access), restaurant.id, starts_at)
    assert created.status_code == 201, created.text
    assert book(Api(second.access), restaurant.id, starts_at).status_code == 409

    cancelled = Api(first.access).post(
        "booking", f"/v1/bookings/{created.json()['id']}/cancel"
    )
    assert cancelled.status_code == 200, cancelled.text
    retry = book(Api(second.access), restaurant.id, starts_at)
    assert retry.status_code == 201, retry.text


def test_bookings_of_different_times_do_not_conflict(single_table_restaurant):
    guest = new_guest()
    api = Api(guest.access)
    for hour in (10, 14, 18):
        resp = book(
            api, single_table_restaurant.id, iso(slot(days=next_day(), hour=hour))
        )
        assert resp.status_code == 201, resp.text
