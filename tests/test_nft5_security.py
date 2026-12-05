import jwt
import pytest
import requests

from helpers import (
    GUEST_PASSWORD,
    URLS,
    Api,
    book,
    create_staff,
    db,
    iso,
    login,
    new_guest,
    next_day,
    register,
    scalar,
    slot,
)

pytestmark = pytest.mark.usefixtures("stack")


def test_password_is_stored_as_argon2_hash(guest):
    with db("identity") as conn:
        stored = scalar(
            conn, "SELECT password_hash FROM users WHERE email = %s", (guest.email,)
        )
    assert stored.startswith("$argon2"), "Пароль должен храниться в виде хэша Argon2"
    assert guest.password not in stored


def test_access_token_lives_fifteen_minutes(guest):
    claims = jwt.decode(guest.access, options={"verify_signature": False})
    assert claims["exp"] - claims["iat"] == 15 * 60
    assert guest.expires_in == 15 * 60
    assert claims["role"] == "guest" and claims["sub"] == guest.id


def test_refresh_token_is_single_use_and_reuse_revokes_session(guest):
    api = Api()
    first = api.post(
        "identity",
        "/v1/auth/refresh",
        json={"refresh_token": guest.refresh},
        token=None,
    )
    assert first.status_code == 200, first.text
    rotated = first.json()["refresh_token"]
    assert rotated != guest.refresh

    reuse = api.post(
        "identity",
        "/v1/auth/refresh",
        json={"refresh_token": guest.refresh},
        token=None,
    )
    assert (
        reuse.status_code == 401
    ), "Повторное использование refresh-токена должно отклоняться"

    # признак кражи: отзывается вся цепочка, включая свежий токен
    after = api.post(
        "identity", "/v1/auth/refresh", json={"refresh_token": rotated}, token=None
    )
    assert (
        after.status_code == 401
    ), "После повторного использования сессия должна быть отозвана"


def test_account_is_locked_after_five_failed_logins():
    guest = register()
    api = Api()
    codes = [login(api, guest.email, "wrong-password-1").status_code for _ in range(5)]
    assert codes == [401] * 5, codes
    assert login(api, guest.email, "wrong-password-1").status_code == 429
    assert (
        login(api, guest.email, guest.password).status_code == 429
    ), "Во время блокировки вход закрыт и с верным паролем"


def test_unknown_email_gets_same_answer_as_wrong_password():
    guest = register()
    api = Api()
    wrong = login(api, guest.email, "wrong-password-1")
    unknown = login(api, "nobody-nft-1@example.com", "wrong-password-1")
    assert wrong.status_code == unknown.status_code == 401
    assert (
        wrong.json() == unknown.json()
    ), "Ответы не должны выдавать, зарегистрирован ли адрес"


@pytest.mark.parametrize(
    "service,path",
    [
        ("booking", "/v1/bookings/my"),
        ("identity", "/v1/users/me"),
        ("notification", "/v1/notifications/my"),
    ],
)
def test_protected_endpoints_reject_requests_without_token(service, path):
    resp = Api().get(service, path, token=None)
    assert resp.status_code in (401, 403)


def test_tampered_token_is_rejected(guest):
    header, payload, signature = guest.access.split(".")
    tampered = ".".join(
        [
            header,
            payload,
            signature[:-2] + ("AA" if not signature.endswith("AA") else "BB"),
        ]
    )
    assert Api(tampered).get("booking", "/v1/bookings/my").status_code == 401


def test_guest_cannot_use_admin_endpoints(guest, multi_table_restaurant):
    api = Api(guest.access)
    attempts = [
        api.post(
            "identity",
            "/v1/admin/users",
            json={
                "email": "nft-x@example.com",
                "password": GUEST_PASSWORD,
                "full_name": "X",
                "role": "admin",
            },
        ),
        api.post(
            "catalog",
            "/v1/restaurants",
            json={"name": "NFT-hack", "address": "a", "city": "c", "timezone": "UTC"},
        ),
        api.get("notification", "/v1/admin/notifications"),
        api.post(
            "booking",
            "/v1/staff/bookings/00000000-0000-0000-0000-000000000000/status",
            json={"status": "SEATED"},
        ),
    ]
    assert [r.status_code for r in attempts] == [403] * len(attempts), [
        r.status_code for r in attempts
    ]


def test_guest_cannot_see_foreign_booking(multi_table_restaurant):
    owner, stranger = new_guest(), new_guest()
    created = book(
        Api(owner.access), multi_table_restaurant.id, iso(slot(days=next_day()))
    )
    assert created.status_code == 201, created.text
    resp = Api(stranger.access).get("booking", f"/v1/bookings/{created.json()['id']}")
    assert (
        resp.status_code == 404
    ), "Чужая бронь не должна ни показываться, ни подтверждать своё существование"


def test_staff_sees_only_own_restaurant(
    admin_token, multi_table_restaurant, single_table_restaurant
):
    own, foreign = multi_table_restaurant, single_table_restaurant
    staff = create_staff(admin_token, own.id)
    guest = new_guest()
    booking = book(Api(guest.access), foreign.id, iso(slot(days=next_day())))
    assert booking.status_code == 201, booking.text
    booking_id = booking.json()["id"]
    day = iso(slot(days=0, hour=0))
    api = Api(staff.access)

    assert api.get("booking", f"/v1/bookings/{booking_id}").status_code == 404
    assert (
        api.get(
            "booking",
            f"/v1/staff/restaurants/{foreign.id}/bookings",
            params={"day": day},
        ).status_code
        == 403
    )
    assert (
        api.post(
            "booking",
            f"/v1/staff/bookings/{booking_id}/status",
            json={"status": "SEATED"},
        ).status_code
        == 404
    )
    assert (
        api.get(
            "booking", f"/v1/staff/restaurants/{own.id}/bookings", params={"day": day}
        ).status_code
        == 200
    )


def test_staff_of_restaurant_sees_its_booking(admin_token, multi_table_restaurant):
    staff = create_staff(admin_token, multi_table_restaurant.id)
    guest = new_guest()
    booking = book(
        Api(guest.access), multi_table_restaurant.id, iso(slot(days=next_day()))
    )
    assert booking.status_code == 201, booking.text
    assert (
        Api(staff.access)
        .get("booking", f"/v1/bookings/{booking.json()['id']}")
        .status_code
        == 200
    )


def test_sql_injection_attempts_do_not_break_services():
    resp = Api().get(
        "catalog", "/v1/restaurants", params={"city": "' OR '1'='1' --"}, token=None
    )
    assert resp.status_code == 200 and resp.json() == []
    resp = login(Api(), "' OR 1=1 --@example.com", "x")
    assert resp.status_code in (401, 422)


def test_malformed_identifiers_are_rejected_without_server_errors(guest):
    resp = Api(guest.access).get("booking", "/v1/bookings/not-a-uuid")
    assert resp.status_code == 422


def test_gateway_sends_content_security_policy():
    resp = requests.get(URLS["gateway"] + "/", timeout=10)
    policy = resp.headers.get("Content-Security-Policy", "")
    assert "default-src 'self'" in policy and "frame-ancestors 'none'" in policy
