from concurrent.futures import ThreadPoolExecutor

import pytest
import requests

from helpers import SERVICES, URLS, admin_login, create_restaurant, new_guest, Api


@pytest.fixture(scope="session")
def stack():
    down = []
    for service in SERVICES:
        try:
            ok = requests.get(URLS[service] + "/health", timeout=3).status_code == 200
        except requests.RequestException:
            ok = False
        if not ok:
            down.append(service)
    if down:
        pytest.skip(
            f"Система не запущена, нет ответа от: {', '.join(down)}. Запустите: docker compose up --build"
        )


@pytest.fixture(scope="session")
def admin_token(stack):
    return admin_login()


@pytest.fixture(scope="module")
def single_table_restaurant(admin_token):
    return create_restaurant(admin_token, tables=(("A", 4),))


@pytest.fixture(scope="module")
def multi_table_restaurant(admin_token):
    return create_restaurant(
        admin_token, tables=(("A", 2), ("B", 4), ("C", 4), ("D", 6), ("E", 8))
    )


@pytest.fixture
def guest(stack):
    return new_guest()


@pytest.fixture(scope="module")
def guests20(stack):
    with ThreadPoolExecutor(8) as pool:
        return list(pool.map(lambda _: new_guest(Api()), range(20)))
