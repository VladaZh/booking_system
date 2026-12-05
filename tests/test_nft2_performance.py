import json
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from helpers import RESULTS_DIR, Api, env, iso, percentile, slot

pytestmark = [pytest.mark.usefixtures("stack"), pytest.mark.performance]
USERS = 20
ITERATIONS = 10
P95_LIMIT_MS = float(env("NFT2_P95_MS", "500"))


@pytest.fixture(scope="module")
def load(multi_table_restaurant, guests20):
    restaurant = multi_table_restaurant

    def worker(args):
        index, guest = args
        api = Api(guest.access)
        availability, creation, errors = [], [], []
        api.get(
            "booking",
            "/v1/availability",
            params={
                "restaurant_id": restaurant.id,
                "starts_at": iso(slot(days=400 + index)),
                "party_size": 2,
            },
        )
        for step in range(ITERATIONS):
            starts_at = iso(slot(days=60 + index * ITERATIONS + step, hour=12))
            resp, ms = api.timed(
                "GET",
                "booking",
                "/v1/availability",
                params={
                    "restaurant_id": restaurant.id,
                    "starts_at": starts_at,
                    "party_size": 2,
                },
            )
            availability.append(ms)
            if resp.status_code != 200:
                errors.append(("availability", resp.status_code))
            resp, ms = api.timed(
                "POST",
                "booking",
                "/v1/bookings",
                headers={"Idempotency-Key": str(uuid.uuid4())},
                json={
                    "restaurant_id": restaurant.id,
                    "starts_at": starts_at,
                    "party_size": 2,
                },
            )
            creation.append(ms)
            if resp.status_code != 201:
                errors.append(("create", resp.status_code))
        return availability, creation, errors

    with ThreadPoolExecutor(USERS) as pool:
        parts = list(pool.map(worker, enumerate(guests20)))
    availability = [ms for a, _, _ in parts for ms in a]
    creation = [ms for _, c, _ in parts for ms in c]
    errors = [e for _, _, errs in parts for e in errs]

    def stats(values):
        return {
            "requests": len(values),
            "p50_ms": round(percentile(values, 50), 1),
            "p95_ms": round(percentile(values, 95), 1),
            "max_ms": round(max(values), 1),
        }

    report = {
        "users": USERS,
        "iterations_per_user": ITERATIONS,
        "limit_p95_ms": P95_LIMIT_MS,
        "availability": stats(availability),
        "create_booking": stats(creation),
        "errors": len(errors),
    }
    RESULTS_DIR.mkdir(exist_ok=True)
    (RESULTS_DIR / "nft2_latency.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("\nНФТ-2:", json.dumps(report, ensure_ascii=False))
    return {
        "availability": availability,
        "creation": creation,
        "errors": errors,
        "report": report,
    }


def test_no_errors_under_load(load):
    assert not load["errors"], f"Ошибки при нагрузке: {load['errors'][:10]}"


def test_availability_search_p95_within_limit(load):
    p95 = percentile(load["availability"], 95)
    assert (
        p95 <= P95_LIMIT_MS
    ), f"Поиск доступности: p95 = {p95:.0f} мс, лимит {P95_LIMIT_MS:.0f} мс"


def test_booking_creation_p95_within_limit(load):
    p95 = percentile(load["creation"], 95)
    assert (
        p95 <= P95_LIMIT_MS
    ), f"Создание брони: p95 = {p95:.0f} мс, лимит {P95_LIMIT_MS:.0f} мс"
