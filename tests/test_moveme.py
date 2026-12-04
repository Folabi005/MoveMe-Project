from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from moveme.models import AuditLog, Booking, Departure, Notification, PaymentEvent


def auth(accounts, email):
    return accounts[email]["headers"]


def booking_request(client, headers, departure_id, key):
    return client.post(
        f"/bookings?departure_id={departure_id}",
        headers={**headers, "Idempotency-Key": key},
    )


def pay(client, headers, booking_id, outcome="success", key="payment-key-0001"):
    return client.post(
        f"/bookings/{booking_id}/payment",
        headers={**headers, "Idempotency-Key": key},
        json={"outcome": outcome},
    )


def test_health_check_verifies_database(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_immediate_solo_booking_is_exclusive_and_trip_completes(
    client, accounts, departure_factory, route_id
):
    start = datetime.now(UTC) + timedelta(minutes=10)
    departure = departure_factory(starts_at=start, mode="solo")
    assert departure.status_code == 201
    departure_id = departure.json()["departure"]["id"]
    passenger_headers = auth(accounts, "one@moveme.test")
    search = client.get(
        f"/departures/search?route_id={route_id}&mode=solo&timing=immediate",
        headers=passenger_headers,
    )
    assert search.json()["available"] is True
    assert search.json()["departures"][0]["id"] == departure_id

    first = booking_request(
        client, passenger_headers, departure_id, "booking-key-one"
    )
    assert first.status_code == 201
    booking_id = first.json()["booking"]["id"]
    repeated = booking_request(
        client, auth(accounts, "one@moveme.test"), departure_id, "booking-key-one"
    )
    assert repeated.status_code == 201
    assert repeated.json()["booking"]["id"] == booking_id

    confirmed = pay(
        client, passenger_headers, booking_id, key="payment-key-one"
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["booking"]["status"] == "confirmed"
    duplicate_payment = pay(
        client, passenger_headers, booking_id, key="payment-key-two"
    )
    assert duplicate_payment.status_code == 200

    blocked = booking_request(
        client, auth(accounts, "two@moveme.test"), departure_id, "booking-key-two"
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "no_capacity"

    driver_headers = auth(accounts, "driver@moveme.test")
    for next_status in ("arrived", "in_progress", "completed"):
        update = client.post(
            f"/departures/{departure_id}/status",
            headers=driver_headers,
            json={"status": next_status},
        )
        assert update.status_code == 200
    history = client.get("/trips/history", headers=passenger_headers).json()["trips"]
    assert history[0]["departure_status"] == "completed"


def test_pooled_final_seat_is_allocated_once_under_concurrency(
    app, client, accounts, route_id
):
    headers = auth(accounts, "driver@moveme.test")
    vehicle = client.put(
        "/vehicles/me",
        headers=headers,
        json={
            "description": "Single-seat test vehicle",
            "registration_identifier": "RACE-001",
            "capacity": 1,
        },
    )
    assert vehicle.status_code == 200
    departure = client.post(
        "/departures",
        headers=headers,
        json={
            "route_id": route_id,
            "starts_at": (datetime.now(UTC) + timedelta(hours=2)).isoformat(),
            "mode": "pooled",
        },
    )
    assert departure.status_code == 201
    departure_id = departure.json()["departure"]["id"]

    def attempt(email, key):
        with TestClient(app) as concurrent_client:
            return booking_request(
                concurrent_client, auth(accounts, email), departure_id, key
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(
            lambda values: attempt(*values),
            [
                ("one@moveme.test", "concurrent-key-one"),
                ("two@moveme.test", "concurrent-key-two"),
            ],
        ))
    assert sorted(response.status_code for response in responses) == [201, 409]
    with app.state.session_factory() as session:
        active = session.scalar(
            select(func.count(Booking.id)).where(
                Booking.departure_id == departure_id,
                Booking.status == "pending_payment",
            )
        )
    assert active == 1


def test_payment_failure_releases_capacity_and_success_after_expiry_is_ignored(
    app, client, accounts, route_id, departure_factory
):
    departure = departure_factory()
    departure_id = departure.json()["departure"]["id"]
    first = booking_request(
        client, auth(accounts, "one@moveme.test"), departure_id, "booking-expiring"
    )
    booking_id = first.json()["booking"]["id"]
    with app.state.session_factory() as session:
        booking = session.get(Booking, booking_id)
        booking.payment_expires_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
        session.commit()

    late = pay(
        client, auth(accounts, "one@moveme.test"), booking_id,
        key="late-payment-key",
    )
    assert late.status_code == 409
    assert late.json()["error"]["code"] == "payment_expired"
    repeated_late = pay(
        client, auth(accounts, "one@moveme.test"), booking_id,
        key="late-payment-key-retry",
    )
    assert repeated_late.status_code == 409
    expired = client.get("/bookings", headers=auth(accounts, "one@moveme.test"))
    assert expired.json()["bookings"][0]["status"] == "payment_expired"

    second = booking_request(
        client, auth(accounts, "two@moveme.test"), departure_id, "booking-after-expiry"
    )
    assert second.status_code == 201
    failed = pay(
        client, auth(accounts, "two@moveme.test"), second.json()["booking"]["id"],
        outcome="failure", key="declined-payment-key",
    )
    assert failed.status_code == 200
    assert failed.json()["booking"]["status"] == "payment_failed"
    third = booking_request(
        client, auth(accounts, "one@moveme.test"), departure_id, "booking-after-failure"
    )
    assert third.status_code == 201
    with app.state.session_factory() as session:
        late_events = session.scalar(
            select(func.count(AuditLog.id)).where(
                AuditLog.entity_type == "booking",
                AuditLog.entity_id == booking_id,
                AuditLog.action == "late_payment_rejected",
            )
        )
    assert late_events == 2


def test_published_snapshot_adjacent_intervals_and_overlap_rejection(
    client, accounts, route_id, departure_factory
):
    start = datetime.now(UTC) + timedelta(hours=3)
    first = departure_factory(starts_at=start)
    assert first.status_code == 201
    departure_id = first.json()["departure"]["id"]
    original_fare = first.json()["departure"]["fare_cents"]

    overlap = departure_factory(starts_at=start + timedelta(minutes=30))
    assert overlap.status_code == 409
    assert overlap.json()["error"]["code"] == "departure_overlap"

    adjacent = departure_factory(starts_at=start + timedelta(minutes=60))
    assert adjacent.status_code == 201

    update = client.patch(
        f"/admin/routes/{route_id}",
        headers=auth(accounts, "admin@moveme.test"),
        json={"pooled_fare_cents": 999999},
    )
    assert update.status_code == 200
    found = client.get(
        f"/departures/search?route_id={route_id}&mode=pooled&timing=scheduled",
        headers=auth(accounts, "one@moveme.test"),
    )
    first_saved = next(
        item for item in found.json()["departures"] if item["id"] == departure_id
    )
    assert first_saved["fare_cents"] == original_fare


def test_driver_cannot_publish_without_vehicle_and_roles_are_isolated(
    client, accounts, route_id
):
    response = client.post(
        "/departures",
        headers=auth(accounts, "driver@moveme.test"),
        json={
            "route_id": route_id,
            "starts_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
            "mode": "solo",
        },
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "vehicle_required"

    admin_only = client.get("/admin/drivers", headers=auth(accounts, "one@moveme.test"))
    assert admin_only.status_code == 403


def test_delayed_active_trip_blocks_starting_another_trip(
    client, accounts, route_id, departure_factory
):
    first_start = datetime.now(UTC) + timedelta(hours=2)
    first = departure_factory(starts_at=first_start)
    second = departure_factory(starts_at=first_start + timedelta(minutes=60))
    assert first.status_code == second.status_code == 201
    first_id = first.json()["departure"]["id"]
    second_id = second.json()["departure"]["id"]
    headers = auth(accounts, "driver@moveme.test")

    for departure_id, next_state in ((first_id, "arrived"), (first_id, "in_progress")):
        response = client.post(
            f"/departures/{departure_id}/status",
            headers=headers,
            json={"status": next_state},
        )
        assert response.status_code == 200
    assert client.post(
        f"/departures/{second_id}/status",
        headers=headers,
        json={"status": "arrived"},
    ).status_code == 200
    blocked = client.post(
        f"/departures/{second_id}/status",
        headers=headers,
        json={"status": "in_progress"},
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "driver_trip_in_progress"


def test_driver_cancellation_refunds_and_notifies_confirmed_passenger(
    app, client, accounts, departure_factory
):
    departure = departure_factory()
    departure_id = departure.json()["departure"]["id"]
    passenger_headers = auth(accounts, "one@moveme.test")
    booking = booking_request(
        client, passenger_headers, departure_id, "booking-to-cancel"
    ).json()["booking"]
    assert pay(
        client, passenger_headers, booking["id"], key="payment-for-cancel"
    ).status_code == 200

    cancelled = client.post(
        f"/departures/{departure_id}/cancel",
        headers=auth(accounts, "driver@moveme.test"),
    )
    assert cancelled.status_code == 200
    booking_list = client.get("/bookings", headers=passenger_headers).json()["bookings"]
    saved = next(item for item in booking_list if item["id"] == booking["id"])
    assert saved["status"] == "cancelled"
    assert saved["payment_status"] == "refunded"
    messages = client.get("/notifications", headers=passenger_headers).json()["notifications"]
    assert any("cancelled this departure" in item["message"] for item in messages)

    with app.state.session_factory() as session:
        refunds = session.scalar(
            select(func.count(PaymentEvent.id)).where(
                PaymentEvent.booking_id == booking["id"],
                PaymentEvent.kind == "refund",
            )
        )
        audit_rows = session.scalar(
            select(func.count(AuditLog.id)).where(
                AuditLog.entity_type == "departure",
                AuditLog.entity_id == departure_id,
                AuditLog.action == "departure_cancelled",
            )
        )
    assert refunds == 1
    assert audit_rows == 1


def test_passenger_cancellation_refunds_once_and_releases_seat(
    app, client, accounts, departure_factory
):
    departure_id = departure_factory().json()["departure"]["id"]
    passenger_headers = auth(accounts, "one@moveme.test")
    booking = booking_request(
        client, passenger_headers, departure_id, "passenger-cancel-key"
    ).json()["booking"]
    assert pay(
        client, passenger_headers, booking["id"], key="passenger-cancel-payment"
    ).status_code == 200

    cancelled = client.post(
        f"/bookings/{booking['id']}/cancel", headers=passenger_headers
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["booking"]["payment_status"] == "refunded"
    repeated = client.post(
        f"/bookings/{booking['id']}/cancel", headers=passenger_headers
    )
    assert repeated.status_code == 409
    other = booking_request(
        client, auth(accounts, "two@moveme.test"), departure_id, "after-cancel-key"
    )
    assert other.status_code == 201
    with app.state.session_factory() as session:
        refund_count = session.scalar(
            select(func.count(PaymentEvent.id)).where(
                PaymentEvent.booking_id == booking["id"],
                PaymentEvent.kind == "refund",
            )
        )
    assert refund_count == 1


def test_confirmed_solo_booking_keeps_exclusive_capacity_after_hold_time(
    app, client, accounts, departure_factory, route_id
):
    departure = departure_factory(mode="solo")
    departure_id = departure.json()["departure"]["id"]
    passenger_headers = auth(accounts, "one@moveme.test")
    booking = booking_request(
        client, passenger_headers, departure_id, "confirmed-seat-key"
    ).json()["booking"]
    assert pay(
        client, passenger_headers, booking["id"], key="confirmed-payment-key"
    ).status_code == 200
    with app.state.session_factory() as session:
        confirmed = session.get(Booking, booking["id"])
        confirmed.payment_expires_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=1)
        session.commit()

    search = client.get(
        f"/departures/search?route_id={route_id}&mode=solo&timing=scheduled",
        headers=passenger_headers,
    )
    assert search.status_code == 200
    assert search.json() == {"departures": [], "available": False}


def test_booking_idempotency_key_cannot_be_reused_for_another_departure(
    client, accounts, departure_factory
):
    start = datetime.now(UTC) + timedelta(hours=4)
    first = departure_factory(starts_at=start)
    second = departure_factory(starts_at=start + timedelta(minutes=60))
    headers = auth(accounts, "one@moveme.test")
    key = "same-booking-idempotency-key"
    assert booking_request(
        client, headers, first.json()["departure"]["id"], key
    ).status_code == 201
    reused = booking_request(
        client, headers, second.json()["departure"]["id"], key
    )
    assert reused.status_code == 409
    assert reused.json()["error"]["code"] == "idempotency_key_reused"


def test_passengers_cannot_read_or_cancel_another_passengers_booking(
    client, accounts, departure_factory
):
    departure_id = departure_factory().json()["departure"]["id"]
    owner = auth(accounts, "one@moveme.test")
    other = auth(accounts, "two@moveme.test")
    booking = booking_request(
        client, owner, departure_id, "private-booking-key"
    ).json()["booking"]
    assert pay(
        client, owner, booking["id"], key="private-payment-key"
    ).status_code == 200

    assert client.get("/bookings", headers=other).json()["bookings"] == []
    hidden = client.post(f"/bookings/{booking['id']}/cancel", headers=other)
    assert hidden.status_code == 404
    private_details = client.get(
        f"/departures/{departure_id}/passengers", headers=owner
    )
    assert private_details.status_code == 403


def test_new_bookings_close_at_departure_time(app, client, accounts, departure_factory):
    departure_id = departure_factory().json()["departure"]["id"]
    with app.state.session_factory() as session:
        departure = session.get(Departure, departure_id)
        departure.starts_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
        session.commit()
    response = booking_request(
        client, auth(accounts, "one@moveme.test"), departure_id, "closed-booking-key"
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "booking_closed"


def test_openapi_documents_response_models_security_and_error_shape(client):
    schema = client.get("/openapi.json").json()
    booking_response = schema["paths"]["/bookings"]["post"]["responses"]["201"]
    assert booking_response["content"]["application/json"]["schema"]["$ref"].endswith(
        "/BookingResponse"
    )
    assert "HTTPBearer" in schema["components"]["securitySchemes"]
    assert schema["components"]["schemas"]["MoveMeErrorResponse"]["properties"]["error"]
    assert "409" in schema["paths"]["/bookings"]["post"]["responses"]


def test_role_interface_and_assets_are_served(client):
    homepage = client.get("/")
    assert homepage.status_code == 200
    assert 'class="hero-art"' in homepage.text
    assert 'href="/static/styles.css?v=2"' in homepage.text
    script = client.get("/static/app.js?v=2")
    stylesheet = client.get("/static/styles.css?v=2")
    assert script.status_code == stylesheet.status_code == 200
    assert "searchRides" in script.text
    assert ".hero-art" in stylesheet.text
    assert "prefers-reduced-motion" in stylesheet.text


def test_disabled_route_disappears_from_discovery_and_cannot_be_booked(
    client, accounts, route_id, departure_factory
):
    departure_id = departure_factory().json()["departure"]["id"]
    admin = auth(accounts, "admin@moveme.test")
    disabled = client.patch(
        f"/admin/routes/{route_id}", headers=admin, json={"enabled": False}
    )
    assert disabled.status_code == 200
    assert client.get("/routes", headers=admin).json()["routes"] == []
    search = client.get(
        f"/departures/search?route_id={route_id}&mode=pooled&timing=scheduled",
        headers=auth(accounts, "one@moveme.test"),
    )
    assert search.json() == {"departures": [], "available": False}
    booking = booking_request(
        client, auth(accounts, "one@moveme.test"), departure_id, "disabled-route-key"
    )
    assert booking.status_code == 409
    assert booking.json()["error"]["code"] == "departure_unavailable"


def test_explicit_no_availability_and_scheduled_booking_is_listed(
    client, accounts, route_id, departure_factory
):
    start = datetime.now(UTC) + timedelta(hours=4)
    departure = departure_factory(starts_at=start)
    assert departure.status_code == 201
    headers = auth(accounts, "one@moveme.test")
    result = client.get(
        f"/departures/search?route_id={route_id}&mode=pooled&timing=scheduled",
        headers=headers,
    ).json()
    assert result["available"] is True
    booking = booking_request(
        client, headers, departure.json()["departure"]["id"], "future-booking-key"
    ).json()["booking"]
    paid = pay(client, headers, booking["id"], key="future-payment-key")
    assert paid.json()["booking"]["status"] == "confirmed"
    upcoming = client.get("/trips/upcoming", headers=headers).json()["trips"]
    assert upcoming[0]["origin"] == "Central Station"
    assert upcoming[0]["fare_cents"] == 350000

    # Fill the vehicle with the remaining seats and ensure the explicit empty state is correct.
    response = client.post(
        "/auth/register",
        json={
            "full_name": "Passenger Three",
            "email": "three@moveme.test",
            "phone": "+2348000000014",
            "password": "MoveMe-testing-password-2026!",
            "role": "passenger",
        },
    )
    assert response.status_code == 201
    third_token = client.post(
        "/auth/login",
        json={
            "email": "three@moveme.test",
            "password": "MoveMe-testing-password-2026!",
        },
    ).json()["access_token"]
    for passenger_headers, booking_key, payment_key in [
        (auth(accounts, "two@moveme.test"), "pooled-seat-two", "pooled-pay-two"),
        ({"Authorization": f"Bearer {third_token}"}, "pooled-seat-three", "pooled-pay-three"),
    ]:
        other = booking_request(
            client, passenger_headers, departure.json()["departure"]["id"], booking_key
        )
        assert other.status_code == 201
        assert pay(
            client, passenger_headers, other.json()["booking"]["id"], key=payment_key
        ).status_code == 200
    empty = client.get(
        f"/departures/search?route_id={route_id}&mode=pooled&timing=scheduled",
        headers=headers,
    ).json()
    assert empty == {"departures": [], "available": False}
