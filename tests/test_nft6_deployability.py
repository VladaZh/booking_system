import os
import shutil
import time

import pytest
import requests

from helpers import (
    SERVICES,
    URLS,
    admin_login,
    all_healthy,
    compose,
    db,
    rows,
    wait_until,
)

EXPECTED_TABLES = {
    "identity": {"users", "refresh_tokens", "outbox"},
    "catalog": {"restaurants", "opening_hours", "dining_tables", "outbox"},
    "booking": {"bookings", "tables_replica", "outbox"},
    "notification": {"notifications", "users_replica", "restaurants_replica", "inbox"},
}


@pytest.mark.usefixtures("stack")
class TestRunningSystem:
    @pytest.mark.parametrize("service", SERVICES)
    def test_service_reports_health(self, service):
        resp = requests.get(URLS[service] + "/health", timeout=5)
        assert resp.status_code == 200 and resp.json() == {"status": "ok"}

    def test_frontend_is_served_by_gateway(self):
        resp = requests.get(URLS["gateway"] + "/", timeout=10)
        assert resp.status_code == 200 and "<html" in resp.text.lower()

    @pytest.mark.parametrize(
        "path", ["/api/identity/health", "/api/catalog/health", "/api/booking/health"]
    )
    def test_gateway_routes_to_services(self, path):
        assert requests.get(URLS["gateway"] + path, timeout=10).status_code == 200

    def test_gateway_proxies_public_catalog_api(self):
        resp = requests.get(URLS["gateway"] + "/api/catalog/v1/restaurants", timeout=10)
        assert resp.status_code == 200 and isinstance(resp.json(), list)

    @pytest.mark.parametrize("service", list(EXPECTED_TABLES))
    def test_migrations_are_applied_automatically(self, service):
        with db(service) as conn:
            versions = [
                v for (v,) in rows(conn, "SELECT version_num FROM alembic_version")
            ]
            tables = {
                t
                for (t,) in rows(
                    conn,
                    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'",
                )
            }
        assert versions, "В базе нет записи о применённой миграции Alembic"
        assert (
            EXPECTED_TABLES[service] <= tables
        ), f"Нет таблиц: {EXPECTED_TABLES[service] - tables}"

    def test_first_administrator_is_created_on_start(self):
        assert admin_login()

    def test_demo_restaurants_are_created_on_start(self):
        names = {
            r["name"]
            for r in requests.get(
                URLS["catalog"] + "/v1/restaurants", timeout=10
            ).json()
        }
        assert {
            "Roma",
            "Firenze",
        } <= names, (
            "Демонстрационные рестораны не созданы (проверьте CATALOG_SEED_DEMO)"
        )


def test_compose_file_is_valid():
    if shutil.which("docker") is None:
        pytest.skip("docker не найден")
    result = compose("config", "-q", timeout=60)
    assert result.returncode == 0, result.stderr


@pytest.mark.destructive
@pytest.mark.slow
def test_clean_start_with_single_command():
    if os.getenv("ALLOW_DESTRUCTIVE") != "1":
        pytest.skip("Удаляет данные окружения: задайте ALLOW_DESTRUCTIVE=1")
    if shutil.which("docker") is None:
        pytest.skip("docker не найден")
    assert compose("down", "-v", timeout=300).returncode == 0
    started = time.monotonic()
    result = compose("up", "-d", "--build", timeout=1200)
    assert result.returncode == 0, result.stderr[-2000:]
    assert wait_until(
        all_healthy, timeout=300, interval=3
    ), "Сервисы не стали доступны за 300 с после запуска"
    elapsed = time.monotonic() - started
    print(f"\nНФТ-7: система готова через {elapsed:.0f} с после команды запуска")
    assert admin_login()
