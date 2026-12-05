import pytest

from helpers import (
    Api,
    book_and_confirm,
    create_restaurant,
    db,
    mails_to,
    new_guest,
    notification_of,
    scalar,
    stopped,
    wait_until,
)

pytestmark = [
    pytest.mark.destructive,
    pytest.mark.slow,
    pytest.mark.usefixtures("stack"),
]


def wait_for_replicas(guest, restaurant):
    with db("notification") as conn:
        ready = wait_until(
            lambda: scalar(
                conn,
                "SELECT count(*) FROM users_replica WHERE user_id = %s",
                (guest.id,),
            )
            == 1
            and scalar(
                conn,
                "SELECT count(*) FROM restaurants_replica WHERE restaurant_id = %s",
                (restaurant.id,),
            )
            == 1,
            timeout=60,
            interval=2,
        )
        conn.rollback()
    assert ready, "Notification не получил данные о госте и ресторане"


def status_of(guest):
    n = notification_of(guest)
    return n["status"] if n else None


def test_booking_works_while_notification_is_down(admin_token):
    restaurant = create_restaurant(admin_token, tables=(("A", 4),))
    guest = new_guest()
    wait_for_replicas(guest, restaurant)

    with stopped("notification"):
        booking_id = book_and_confirm(guest, restaurant)
        resp = Api(guest.access).get("booking", f"/v1/bookings/{booking_id}")
        assert resp.status_code == 200 and resp.json()["status"] == "CONFIRMED"

    assert wait_until(
        lambda: status_of(guest) == "SENT", timeout=180, interval=3
    ), f"После запуска Notification письмо не отправлено, статус: {status_of(guest)}"
    assert wait_until(
        lambda: mails_to(guest.email), timeout=60, interval=2
    ), "Письма нет в почтовом сервере"


def test_booking_works_while_mail_server_is_down(admin_token):
    restaurant = create_restaurant(admin_token, tables=(("A", 4),))
    guest = new_guest()
    wait_for_replicas(guest, restaurant)

    with stopped("mailpit"):
        booking_id = book_and_confirm(guest, restaurant)
        assert wait_until(
            lambda: notification_of(guest) is not None, timeout=60, interval=2
        ), "Уведомление не создано"
        assert (
            Api(guest.access)
            .get("booking", f"/v1/bookings/{booking_id}")
            .json()["status"]
            == "CONFIRMED"
        )
        assert status_of(guest) != "SENT"

    assert wait_until(
        lambda: status_of(guest) == "SENT", timeout=300, interval=5
    ), f"После восстановления почтового сервера письмо не отправлено, статус: {status_of(guest)}"
    assert wait_until(lambda: mails_to(guest.email), timeout=60, interval=2)


def test_events_are_not_lost_while_broker_is_down(admin_token):
    restaurant = create_restaurant(admin_token, tables=(("A", 4),))
    guest = new_guest()
    wait_for_replicas(guest, restaurant)

    with stopped("rabbitmq"):
        booking_id = book_and_confirm(guest, restaurant)
        with db("booking") as conn:
            waiting = wait_until(
                lambda: (conn.rollback() or True)
                and scalar(
                    conn,
                    "SELECT count(*) FROM outbox WHERE published_at IS NULL AND payload->>'booking_id' = %s",
                    (booking_id,),
                )
                >= 1,
                timeout=20,
                interval=1,
            )
        assert waiting, "События брони не накапливаются в outbox"

    with db("booking") as conn:
        published = wait_until(
            lambda: (conn.rollback() or True)
            and scalar(
                conn,
                "SELECT count(*) FROM outbox WHERE published_at IS NULL AND payload->>'booking_id' = %s",
                (booking_id,),
            )
            == 0,
            timeout=180,
            interval=3,
        )
    assert published, "После восстановления брокера события не опубликованы"
    assert wait_until(
        lambda: status_of(guest) == "SENT", timeout=240, interval=5
    ), f"Письмо не отправлено после восстановления брокера, статус: {status_of(guest)}"
