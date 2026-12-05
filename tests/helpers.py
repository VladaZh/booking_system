import itertools
import math
import os
import shutil
import subprocess
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = ROOT / "docker-compose.yml"
RESULTS_DIR = Path(__file__).resolve().parent / "results"


def env(name, default):
    return os.getenv(name, default)


URLS = {
    "identity": env("IDENTITY_URL", "http://localhost:8002"),
    "catalog": env("CATALOG_URL", "http://localhost:8001"),
    "booking": env("BOOKING_URL", "http://localhost:8000"),
    "notification": env("NOTIFICATION_URL", "http://localhost:8003"),
    "gateway": env("GATEWAY_URL", "http://localhost"),
    "mailpit": env("MAILPIT_URL", "http://localhost:8025"),
}
SERVICES = ("identity", "catalog", "booking", "notification")
DATABASES = {
    "identity": "identity",
    "catalog": "catalog",
    "booking": "booking",
    "notification": "notification",
}

ADMIN_EMAIL = env("ADMIN_EMAIL", "admin@example.com")
ADMIN_PASSWORD = env("ADMIN_PASSWORD", "admin12345")
GUEST_PASSWORD = "Passw0rd-nft-1"
SLOT_MINUTES = int(env("SLOT_MINUTES", "90"))
ACTIVE_STATUSES = ("PENDING", "CONFIRMED", "SEATED")

_DEFAULT = object()
_day_counter = itertools.count(10)


class Api:
    def __init__(self, token=None):
        self.session = requests.Session()
        self.token = token

    def request(
        self,
        method,
        service,
        path,
        token=_DEFAULT,
        json=None,
        params=None,
        headers=None,
        timeout=30,
    ):
        h = dict(headers or {})
        tok = self.token if token is _DEFAULT else token
        if tok:
            h["Authorization"] = f"Bearer {tok}"
        return self.session.request(
            method,
            URLS[service] + path,
            json=json,
            params=params,
            headers=h,
            timeout=timeout,
        )

    def get(self, service, path, **kw):
        return self.request("GET", service, path, **kw)

    def post(self, service, path, **kw):
        return self.request("POST", service, path, **kw)

    def patch(self, service, path, **kw):
        return self.request("PATCH", service, path, **kw)

    def timed(self, method, service, path, **kw):
        t0 = time.perf_counter()
        resp = self.request(method, service, path, **kw)
        return resp, (time.perf_counter() - t0) * 1000


def safe_json(resp):
    try:
        return resp.json()
    except ValueError:
        return None


def wait_until(predicate, timeout=30.0, interval=1.0):
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() >= deadline:
            return None
        time.sleep(interval)


def percentile(values, p):
    ordered = sorted(values)
    index = max(0, math.ceil(p / 100 * len(ordered)) - 1)
    return ordered[index]


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def slot(days, hour=12):
    base = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    return base.replace(hour=hour) + timedelta(days=days)


def next_day():
    return next(_day_counter)


def parse_dt(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@dataclass
class Guest:
    email: str
    password: str
    id: str
    access: str = ""
    refresh: str = ""
    expires_in: int = 0


@dataclass
class Restaurant:
    id: str
    name: str
    table_ids: list = field(default_factory=list)


def register(api=None):
    api = api or Api()
    email = f"nft-{uuid.uuid4().hex[:12]}@example.com"
    resp = api.post(
        "identity",
        "/v1/auth/register",
        json={"email": email, "password": GUEST_PASSWORD, "full_name": "NFT Гость"},
        token=None,
    )
    assert resp.status_code == 201, resp.text
    return Guest(email=email, password=GUEST_PASSWORD, id=resp.json()["id"])


def login(api, email, password):
    return api.post(
        "identity",
        "/v1/auth/login",
        json={"email": email, "password": password},
        token=None,
    )


def new_guest(api=None):
    api = api or Api()
    guest = register(api)
    resp = login(api, guest.email, guest.password)
    assert resp.status_code == 200, resp.text
    pair = resp.json()
    guest.access, guest.refresh, guest.expires_in = (
        pair["access_token"],
        pair["refresh_token"],
        pair["expires_in"],
    )
    return guest


def admin_login():
    resp = login(Api(), ADMIN_EMAIL, ADMIN_PASSWORD)
    assert (
        resp.status_code == 200
    ), f"Не удалось войти администратором: {resp.status_code} {resp.text}"
    return resp.json()["access_token"]


def create_restaurant(admin_token, tables=(("A", 4),), tz="Europe/Moscow"):
    api = Api(admin_token)
    name = f"NFT-{uuid.uuid4().hex[:8]}"
    resp = api.post(
        "catalog",
        "/v1/restaurants",
        json={
            "name": name,
            "address": "ул. Тестовая, 1",
            "city": "Тест",
            "timezone": tz,
            "slot_minutes": 90,
            "booking_horizon_days": 365,
            "hours": [],
        },
    )
    assert resp.status_code == 201, resp.text
    restaurant = Restaurant(id=resp.json()["id"], name=name)
    for label, capacity in tables:
        r = api.post(
            "catalog",
            f"/v1/restaurants/{restaurant.id}/tables",
            json={"label": label, "capacity": capacity},
        )
        assert r.status_code == 201, r.text
        restaurant.table_ids.append(r.json()["id"])
    far = iso(slot(days=500))

    def replicated():
        a = api.get(
            "booking",
            "/v1/availability",
            params={"restaurant_id": restaurant.id, "starts_at": far, "party_size": 1},
        )
        return a.status_code == 200 and len(a.json()) == len(tables)

    assert wait_until(
        replicated, timeout=60, interval=1
    ), "Booking не получил столы из Catalog за 60 с"
    return restaurant


def create_staff(admin_token, restaurant_id):
    api = Api(admin_token)
    email = f"nft-staff-{uuid.uuid4().hex[:10]}@example.com"
    resp = api.post(
        "identity",
        "/v1/admin/users",
        json={
            "email": email,
            "password": GUEST_PASSWORD,
            "full_name": "NFT Сотрудник",
            "role": "staff",
            "restaurant_id": restaurant_id,
        },
    )
    assert resp.status_code == 201, resp.text
    pair = login(Api(), email, GUEST_PASSWORD).json()
    return Guest(
        email=email,
        password=GUEST_PASSWORD,
        id=resp.json()["id"],
        access=pair["access_token"],
        refresh=pair["refresh_token"],
        expires_in=pair["expires_in"],
    )


def book(api, restaurant_id, starts_at, party_size=2, key=None):
    headers = {"Idempotency-Key": key} if key else {}
    return api.post(
        "booking",
        "/v1/bookings",
        headers=headers,
        json={
            "restaurant_id": restaurant_id,
            "starts_at": starts_at,
            "party_size": party_size,
        },
    )


def book_and_confirm(guest, restaurant, day=None, hour=12):
    api = Api(guest.access)
    created = book(
        api, restaurant.id, iso(slot(day if day is not None else next_day(), hour))
    )
    assert created.status_code == 201, created.text
    booking_id = created.json()["id"]
    confirmed = api.post("booking", f"/v1/bookings/{booking_id}/confirm")
    assert confirmed.status_code == 200, confirmed.text
    return booking_id


@contextmanager
def db(service):
    psycopg = pytest.importorskip(
        "psycopg", reason="нужен пакет psycopg для проверок БД"
    )
    try:
        conn = psycopg.connect(
            host=env("DB_HOST", "localhost"),
            port=int(env("DB_PORT", "5434")),
            user=env("DB_USER", "booking"),
            password=env("DB_PASSWORD", "booking"),
            dbname=DATABASES[service],
            connect_timeout=5,
        )
    except psycopg.OperationalError as e:
        pytest.skip(f"База {service} недоступна: {e}")
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()


def scalar(conn, sql, params=()):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
        return row[0] if row else None


def rows(conn, sql, params=()):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def compose(*args, timeout=600):
    return subprocess.run(
        ["docker", "compose", "-f", str(COMPOSE_FILE), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def require_compose_running(service):
    if shutil.which("docker") is None:
        pytest.skip("docker не найден")
    result = compose("ps", "-q", service, timeout=60)
    if result.returncode != 0 or not result.stdout.strip():
        pytest.skip(f"Сервис {service} не запущен через docker compose")


@contextmanager
def stopped(service):
    require_compose_running(service)
    result = compose("stop", service)
    assert result.returncode == 0, result.stderr
    try:
        yield
    finally:
        compose("start", service)
        wait_until(lambda: all_healthy(), timeout=120, interval=2)


def service_healthy(service):
    try:
        resp = requests.get(URLS[service] + "/health", timeout=3)
        return resp.status_code == 200
    except requests.RequestException:
        return False


def all_healthy():
    return all(service_healthy(s) for s in SERVICES)


def mails_to(address):
    try:
        resp = requests.get(
            URLS["mailpit"] + "/api/v1/messages", params={"limit": 200}, timeout=10
        )
    except requests.RequestException:
        return []
    if resp.status_code != 200:
        return []
    found = []
    for message in resp.json().get("messages", []):
        if any(
            (t.get("Address") or "").lower() == address.lower()
            for t in message.get("To") or []
        ):
            found.append(message)
    return found


def notification_of(guest, kind="booking_confirmed"):
    resp = Api(guest.access).get("notification", "/v1/notifications/my")
    if resp.status_code != 200:
        return None
    return next((n for n in resp.json() if n["kind"] == kind), None)
