import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Iterator

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from moveme.config import Settings, load_settings
from moveme.database import Base, create_database, get_session
from moveme.models import (
    AuditLog,
    Booking,
    Departure,
    Issue,
    Notification,
    PaymentEvent,
    Route,
    User,
    Vehicle,
)
from moveme.schemas import (
    DepartureInput,
    DepartureStatusInput,
    AuditListResponse,
    AuthResponse,
    BookingListResponse,
    BookingResponse,
    DepartureCancellationResponse,
    DepartureListResponse,
    DepartureResponse,
    DepartureSearchResponse,
    DriverAccessInput,
    DriverListResponse,
    DriverResponse,
    HealthResponse,
    IssueInput,
    IssueListResponse,
    IssueResponse,
    IssueStatusInput,
    LoginInput,
    MyVehicleResponse,
    NotificationListResponse,
    PaymentInput,
    PassengerListResponse,
    RegisterInput,
    RouteListResponse,
    RouteResponse,
    RouteInput,
    RouteUpdateInput,
    TripListResponse,
    UserResponse,
    VehicleResponse,
    VehicleInput,
)
from moveme.security import create_access_token, hash_password, verify_password


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def utc_iso(value: datetime) -> str:
    return value.replace(tzinfo=UTC).isoformat()


def api_error(code: str, message: str, http_status: int) -> HTTPException:
    return HTTPException(
        status_code=http_status, detail={"code": code, "message": message}
    )


@contextmanager
def write_transaction(db: Session) -> Iterator[None]:
    db.commit()
    if db.bind is not None and db.bind.dialect.name == "sqlite":
        db.execute(text("BEGIN IMMEDIATE"))
    else:
        db.begin()
    try:
        yield
        db.commit()
    except Exception:
        db.rollback()
        raise


def audit(
    db: Session,
    actor_id: int | None,
    action: str,
    entity_type: str,
    entity_id: int,
    details: dict | None = None,
) -> None:
    db.add(
        AuditLog(
            actor_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details=json.dumps(details or {}, separators=(",", ":")),
            created_at=utcnow(),
        )
    )


def notify(db: Session, user_id: int, message: str) -> None:
    db.add(Notification(user_id=user_id, message=message, created_at=utcnow()))


def expire_pending_bookings(db: Session, now: datetime) -> None:
    expired = db.scalars(
        select(Booking).where(
            Booking.status == "pending_payment",
            Booking.payment_expires_at <= now,
        )
    ).all()
    for booking in expired:
        booking.status = "payment_expired"
        booking.payment_status = "expired"
        booking.updated_at = now
        db.add(
            PaymentEvent(
                booking_id=booking.id,
                idempotency_key=f"expiry:{booking.id}",
                kind="expired",
                amount_cents=booking.fare_cents,
                created_at=now,
            )
        )
        audit(
            db,
            None,
            "payment_expired",
            "booking",
            booking.id,
            {"reason": "payment_hold_elapsed"},
        )


def available_capacity(db: Session, departure: Departure, now: datetime) -> int:
    occupied = db.scalar(
        select(func.coalesce(func.sum(Booking.passenger_count), 0)).where(
            Booking.departure_id == departure.id,
            Booking.status.in_(("pending_payment", "confirmed")),
            or_(
                Booking.status == "confirmed",
                Booking.payment_expires_at > now,
            ),
        )
    )
    if departure.mode == "solo":
        return 0 if occupied else 1
    return max(0, departure.capacity - int(occupied or 0))


def user_view(user: User) -> dict:
    return {
        "id": user.id,
        "full_name": user.full_name,
        "email": user.email,
        "phone": user.phone,
        "role": user.role,
        "enabled": user.enabled,
    }


def route_view(route: Route) -> dict:
    return {
        "id": route.id,
        "origin": route.origin,
        "destination": route.destination,
        "duration_minutes": route.duration_minutes,
        "solo_fare_cents": route.solo_fare_cents,
        "pooled_fare_cents": route.pooled_fare_cents,
        "enabled": route.enabled,
    }


def departure_view(
    db: Session, departure: Departure, now: datetime, driver_name: str | None = None
) -> dict:
    driver = db.get(User, departure.driver_id)
    return {
        "id": departure.id,
        "route_id": departure.route_id,
        "origin": departure.origin,
        "destination": departure.destination,
        "starts_at": utc_iso(departure.starts_at),
        "ends_at": utc_iso(
            departure.starts_at + timedelta(minutes=departure.duration_minutes)
        ),
        "duration_minutes": departure.duration_minutes,
        "mode": departure.mode,
        "capacity": departure.capacity,
        "available_capacity": available_capacity(db, departure, now),
        "fare_cents": departure.fare_cents,
        "status": departure.status,
        "driver": driver_name or (driver.full_name if driver else "Unavailable"),
    }


def booking_view(db: Session, booking: Booking) -> dict:
    departure = db.get(Departure, booking.departure_id)
    return {
        "id": booking.id,
        "departure_id": booking.departure_id,
        "origin": departure.origin if departure else "",
        "destination": departure.destination if departure else "",
        "departure_time": utc_iso(departure.starts_at) if departure else None,
        "departure_status": departure.status if departure else "unavailable",
        "mode": departure.mode if departure else "",
        "fare_cents": booking.fare_cents,
        "status": booking.status,
        "payment_status": booking.payment_status,
        "payment_expires_at": utc_iso(booking.payment_expires_at),
        "created_at": utc_iso(booking.created_at),
    }


def create_app(
    database_url: str | None = None,
    settings: Settings | None = None,
    initialize_schema: bool = False,
) -> FastAPI:
    app_settings = settings or load_settings()
    if app_settings.token_expiry_minutes <= 0 or app_settings.payment_hold_minutes <= 0:
        raise RuntimeError("Token expiry and payment hold durations must be positive")
    if app_settings.environment == "production" and len(app_settings.secret_key.encode()) < 32:
        raise RuntimeError("MOVEME_SECRET_KEY must contain at least 32 bytes in production")

    engine, session_factory = create_database(database_url or app_settings.database_url)
    if initialize_schema:
        Base.metadata.create_all(engine)

    app = FastAPI(
        title="MoveMe API",
        version="1.0.0",
        description=(
            "Ride discovery, solo and pooled bookings, simulated payments, "
            "driver trip progress, and administration."
        ),
    )
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.settings = app_settings
    bearer = HTTPBearer(auto_error=False)
    if app_settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(app_settings.cors_origins),
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT", "PATCH"],
            allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
        )

    def get_db() -> Iterator[Session]:
        yield from get_session(session_factory)

    def current_user(
        credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
        db: Session = Depends(get_db),
    ) -> User:
        if credentials is None or credentials.scheme.casefold() != "bearer":
            raise api_error("unauthorized", "A bearer access token is required", 401)
        try:
            claims = jwt.decode(
                credentials.credentials,
                app_settings.secret_key,
                algorithms=["HS256"],
                options={"require": ["sub", "exp"]},
            )
            user_id = int(claims["sub"])
        except (jwt.InvalidTokenError, KeyError, ValueError):
            raise api_error("invalid_token", "The access token is invalid or expired", 401)
        user = db.get(User, user_id)
        if user is None:
            raise api_error("invalid_token", "The access token is invalid or expired", 401)
        return user

    def require_role(user: User, *roles: str) -> None:
        if user.role not in roles:
            raise api_error("forbidden", "Your role cannot perform this action", 403)

    def require_enabled_driver(user: User) -> None:
        require_role(user, "driver")
        if not user.enabled:
            raise api_error("driver_disabled", "This driver account is disabled", 403)

    @app.exception_handler(HTTPException)
    async def http_error_handler(_request: Request, exc: HTTPException) -> JSONResponse:
        if isinstance(exc.detail, dict):
            detail = exc.detail
        else:
            detail = {"code": "request_failed", "message": str(exc.detail)}
        return JSONResponse(status_code=exc.status_code, content={"error": detail})

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = [
            {
                "field": ".".join(str(part) for part in error["loc"]),
                "message": error["msg"],
            }
            for error in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "The request contains invalid fields",
                    "fields": errors,
                }
            },
        )

    @app.get("/health", tags=["system"], response_model=HealthResponse)
    def health(db: Session = Depends(get_db)) -> dict:
        db.execute(text("SELECT 1"))
        return {"status": "ok"}

    @app.post(
        "/auth/register",
        status_code=status.HTTP_201_CREATED,
        tags=["authentication"],
        response_model=UserResponse,
    )
    def register(payload: RegisterInput, db: Session = Depends(get_db)) -> dict:
        email = payload.email.casefold()
        if db.scalar(select(User.id).where(User.email == email)) is not None:
            raise api_error("email_in_use", "An account with this email already exists", 409)
        user = User(
            full_name=payload.full_name,
            email=email,
            phone=payload.phone,
            password_hash=hash_password(payload.password),
            role=payload.role,
            enabled=True,
            created_at=utcnow(),
        )
        try:
            with write_transaction(db):
                db.add(user)
                db.flush()
        except IntegrityError:
            raise api_error("email_in_use", "An account with this email already exists", 409)
        return {"user": user_view(user)}

    @app.post("/auth/login", tags=["authentication"], response_model=AuthResponse)
    def login(payload: LoginInput, db: Session = Depends(get_db)) -> dict:
        user = db.scalar(select(User).where(User.email == payload.email))
        if user is None or not verify_password(payload.password, user.password_hash):
            raise api_error("invalid_credentials", "Email or password is incorrect", 401)
        return {
            "access_token": create_access_token(user.id, app_settings),
            "token_type": "bearer",
            "expires_in": app_settings.token_expiry_minutes * 60,
            "user": user_view(user),
        }

    @app.get("/me", tags=["authentication"], response_model=UserResponse)
    def me(user: User = Depends(current_user)) -> dict:
        return {"user": user_view(user)}

    @app.get("/vehicles/me", tags=["vehicles"], response_model=MyVehicleResponse)
    def get_my_vehicle(
        user: User = Depends(current_user), db: Session = Depends(get_db)
    ) -> dict:
        require_role(user, "driver")
        vehicle = db.scalar(select(Vehicle).where(Vehicle.driver_id == user.id))
        return {"vehicle": vehicle_view(vehicle) if vehicle else None}

    def vehicle_view(vehicle: Vehicle) -> dict:
        return {
            "id": vehicle.id,
            "description": vehicle.description,
            "registration_identifier": vehicle.registration_identifier,
            "capacity": vehicle.capacity,
        }

    @app.put("/vehicles/me", tags=["vehicles"], response_model=VehicleResponse)
    def save_my_vehicle(
        payload: VehicleInput,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        require_enabled_driver(user)
        registration = payload.registration_identifier.upper()
        try:
            with write_transaction(db):
                vehicle = db.scalar(select(Vehicle).where(Vehicle.driver_id == user.id))
                if vehicle is None:
                    vehicle = Vehicle(
                        driver_id=user.id,
                        description=payload.description,
                        registration_identifier=registration,
                        capacity=payload.capacity,
                        created_at=utcnow(),
                    )
                    db.add(vehicle)
                else:
                    vehicle.description = payload.description
                    vehicle.registration_identifier = registration
                    vehicle.capacity = payload.capacity
                db.flush()
        except IntegrityError:
            raise api_error(
                "vehicle_registration_in_use",
                "This registration identifier is already assigned to another vehicle",
                409,
            )
        return {"vehicle": vehicle_view(vehicle)}

    @app.get("/routes", tags=["routes"], response_model=RouteListResponse)
    def list_routes(
        _user: User = Depends(current_user), db: Session = Depends(get_db)
    ) -> dict:
        routes = db.scalars(
            select(Route).where(Route.enabled.is_(True)).order_by(Route.origin, Route.destination)
        ).all()
        return {"routes": [route_view(route) for route in routes]}

    @app.get(
        "/admin/routes", tags=["administration"], response_model=RouteListResponse
    )
    def list_admin_routes(
        include_disabled: bool = True,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        require_role(user, "admin")
        query = select(Route)
        if not include_disabled:
            query = query.where(Route.enabled.is_(True))
        routes = db.scalars(query.order_by(Route.origin, Route.destination)).all()
        return {"routes": [route_view(route) for route in routes]}

    @app.post(
        "/admin/routes",
        status_code=201,
        tags=["administration"],
        response_model=RouteResponse,
    )
    def create_route(
        payload: RouteInput,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        require_role(user, "admin")
        route = Route(**payload.model_dump(), enabled=True, created_at=utcnow())
        with write_transaction(db):
            db.add(route)
            db.flush()
            audit(db, user.id, "route_created", "route", route.id)
        return {"route": route_view(route)}

    @app.patch(
        "/admin/routes/{route_id}",
        tags=["administration"],
        response_model=RouteResponse,
    )
    def update_route(
        route_id: int,
        payload: RouteUpdateInput,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        require_role(user, "admin")
        changes = payload.model_dump(exclude_unset=True)
        if not changes or any(value is None for value in changes.values()):
            raise api_error("invalid_route_update", "Provide at least one non-null route field", 422)
        with write_transaction(db):
            route = db.get(Route, route_id)
            if route is None:
                raise api_error("route_not_found", "Route was not found", 404)
            for field, value in changes.items():
                setattr(route, field, value)
            audit(db, user.id, "route_updated", "route", route.id, changes)
        return {"route": route_view(route)}

    @app.get(
        "/admin/drivers", tags=["administration"], response_model=DriverListResponse
    )
    def list_drivers(
        user: User = Depends(current_user), db: Session = Depends(get_db)
    ) -> dict:
        require_role(user, "admin")
        drivers = db.scalars(select(User).where(User.role == "driver").order_by(User.id)).all()
        return {
            "drivers": [
                {**user_view(driver), "has_vehicle": db.scalar(
                    select(Vehicle.id).where(Vehicle.driver_id == driver.id)
                ) is not None}
                for driver in drivers
            ]
        }

    @app.patch(
        "/admin/drivers/{driver_id}",
        tags=["administration"],
        response_model=DriverResponse,
    )
    def set_driver_access(
        driver_id: int,
        payload: DriverAccessInput,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        require_role(user, "admin")
        with write_transaction(db):
            driver = db.get(User, driver_id)
            if driver is None or driver.role != "driver":
                raise api_error("driver_not_found", "Driver was not found", 404)
            driver.enabled = payload.enabled
            audit(db, user.id, "driver_access_changed", "user", driver.id, {
                "enabled": driver.enabled
            })
        return {"driver": user_view(driver)}

    @app.post(
        "/departures",
        status_code=201,
        tags=["departures"],
        response_model=DepartureResponse,
    )
    def publish_departure(
        payload: DepartureInput,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        require_enabled_driver(user)
        if payload.starts_at.tzinfo is None or payload.starts_at.utcoffset() is None:
            raise api_error("timezone_required", "Departure time must include a timezone", 422)
        starts_at = payload.starts_at.astimezone(UTC).replace(tzinfo=None)
        now = utcnow()
        if starts_at <= now:
            raise api_error("departure_in_past", "Departure time must be in the future", 422)

        with write_transaction(db):
            vehicle = db.scalar(select(Vehicle).where(Vehicle.driver_id == user.id))
            if vehicle is None:
                raise api_error("vehicle_required", "Add a vehicle before publishing departures", 409)
            route = db.get(Route, payload.route_id)
            if route is None or not route.enabled:
                raise api_error("route_unavailable", "The selected route is not available", 404)

            ends_at = starts_at + timedelta(minutes=route.duration_minutes)
            candidates = db.scalars(
                select(Departure).where(
                    Departure.status != "cancelled",
                    Departure.starts_at < ends_at,
                    Departure.starts_at >= starts_at - timedelta(minutes=1440),
                    or_(
                        Departure.driver_id == user.id,
                        Departure.vehicle_id == vehicle.id,
                    ),
                )
            ).all()
            overlapping = next(
                (
                    item.id
                    for item in candidates
                    if item.starts_at + timedelta(minutes=item.duration_minutes) > starts_at
                ),
                None,
            )
            if overlapping is not None:
                raise api_error(
                    "departure_overlap",
                    "This departure overlaps an active trip for the driver or vehicle",
                    409,
                )
            departure = Departure(
                driver_id=user.id,
                vehicle_id=vehicle.id,
                route_id=route.id,
                origin=route.origin,
                destination=route.destination,
                starts_at=starts_at,
                duration_minutes=route.duration_minutes,
                mode=payload.mode,
                capacity=vehicle.capacity,
                fare_cents=(
                    route.solo_fare_cents
                    if payload.mode == "solo"
                    else route.pooled_fare_cents
                ),
                status="scheduled",
                created_at=now,
            )
            db.add(departure)
            db.flush()
            audit(db, user.id, "departure_published", "departure", departure.id, {
                "route_id": route.id,
                "starts_at": utc_iso(starts_at),
                "mode": payload.mode,
                "fare_cents": departure.fare_cents,
                "capacity": departure.capacity,
            })
        return {"departure": departure_view(db, departure, now)}

    @app.get(
        "/departures/search",
        tags=["departures"],
        response_model=DepartureSearchResponse,
    )
    def search_departures(
        route_id: int = Query(gt=0),
        mode: str = Query(pattern="^(solo|pooled)$"),
        timing: str = Query(pattern="^(immediate|scheduled)$"),
        after: datetime | None = None,
        _user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        now = utcnow()
        cutoff = now + timedelta(minutes=15)
        if after is not None:
            if after.tzinfo is None or after.utcoffset() is None:
                raise api_error("timezone_required", "Search time must include a timezone", 422)
            after = after.astimezone(UTC).replace(tzinfo=None)
        if timing == "immediate":
            lower_bound, upper_bound = now, cutoff
        else:
            lower_bound = max(cutoff, after) if after is not None else cutoff
            upper_bound = None

        with write_transaction(db):
            expire_pending_bookings(db, now)
            route = db.get(Route, route_id)
            if route is None or not route.enabled:
                return {"departures": [], "available": False}
            conditions = [
                Departure.route_id == route_id,
                Departure.mode == mode,
                Departure.starts_at > lower_bound if timing == "scheduled" else
                Departure.starts_at >= lower_bound,
                Departure.status.in_(("scheduled", "arrived")),
            ]
            if upper_bound is not None:
                conditions.append(Departure.starts_at <= upper_bound)
            departures = db.scalars(
                select(Departure)
                .where(*conditions)
                .order_by(Departure.starts_at)
            ).all()
            matches = [
                departure_view(db, departure, now)
                for departure in departures
                if departure.starts_at > now
                and available_capacity(db, departure, now) > 0
                and db.get(User, departure.driver_id) is not None
                and db.get(User, departure.driver_id).enabled
            ]
        return {"departures": matches, "available": bool(matches)}

    @app.get(
        "/departures/mine",
        tags=["departures"],
        response_model=DepartureListResponse,
    )
    def my_departures(
        user: User = Depends(current_user), db: Session = Depends(get_db)
    ) -> dict:
        require_role(user, "driver")
        now = utcnow()
        with write_transaction(db):
            expire_pending_bookings(db, now)
            departures = db.scalars(
                select(Departure)
                .where(Departure.driver_id == user.id)
                .order_by(Departure.starts_at.desc())
            ).all()
            result = [departure_view(db, item, now) for item in departures]
        return {"departures": result}

    @app.get(
        "/departures/{departure_id}/passengers",
        tags=["departures"],
        response_model=PassengerListResponse,
    )
    def departure_passengers(
        departure_id: int,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        require_enabled_driver(user)
        departure = db.get(Departure, departure_id)
        if departure is None:
            raise api_error("departure_not_found", "Departure was not found", 404)
        if departure.driver_id != user.id:
            raise api_error("forbidden", "Passenger details are limited to your departures", 403)
        bookings = db.scalars(
            select(Booking).where(
                Booking.departure_id == departure.id,
                Booking.status == "confirmed",
            )
        ).all()
        passengers = []
        for booking in bookings:
            passenger = db.get(User, booking.passenger_id)
            if passenger:
                passengers.append({
                    "booking_id": booking.id,
                    "full_name": passenger.full_name,
                    "phone": passenger.phone,
                    "fare_cents": booking.fare_cents,
                })
        return {"passengers": passengers}

    @app.post(
        "/bookings",
        status_code=201,
        tags=["bookings"],
        response_model=BookingResponse,
    )
    def create_booking(
        departure_id: int = Query(gt=0),
        idempotency_key: str = Header(alias="Idempotency-Key", min_length=8, max_length=128),
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        require_role(user, "passenger")
        now = utcnow()
        result: Booking | None = None
        with write_transaction(db):
            expire_pending_bookings(db, now)
            existing = db.scalar(
                select(Booking).where(
                    Booking.passenger_id == user.id,
                    Booking.idempotency_key == idempotency_key,
                )
            )
            if existing is not None:
                if existing.departure_id != departure_id:
                    raise api_error(
                        "idempotency_key_reused",
                        "Booking key was already used for a different departure",
                        409,
                    )
                result = existing
            else:
                departure = db.get(Departure, departure_id)
                if departure is None:
                    raise api_error("departure_not_found", "Departure was not found", 404)
                route = db.get(Route, departure.route_id)
                driver = db.get(User, departure.driver_id)
                if route is None or not route.enabled or driver is None or not driver.enabled:
                    raise api_error(
                        "departure_unavailable",
                        "This route or driver is no longer available for new bookings",
                        409,
                    )
                if departure.starts_at <= now:
                    raise api_error("booking_closed", "Bookings close at departure time", 409)
                if departure.status not in ("scheduled", "arrived"):
                    raise api_error("booking_closed", "This departure is no longer bookable", 409)
                if available_capacity(db, departure, now) <= 0:
                    raise api_error("no_capacity", "No seats are available on this departure", 409)
                result = Booking(
                    passenger_id=user.id,
                    departure_id=departure.id,
                    idempotency_key=idempotency_key,
                    passenger_count=1,
                    fare_cents=departure.fare_cents,
                    status="pending_payment",
                    payment_status="pending",
                    payment_expires_at=now + timedelta(
                        minutes=app_settings.payment_hold_minutes
                    ),
                    created_at=now,
                    updated_at=now,
                )
                db.add(result)
                db.flush()
                audit(db, user.id, "booking_payment_pending", "booking", result.id, {
                    "departure_id": departure.id,
                    "fare_cents": result.fare_cents,
                    "payment_expires_at": utc_iso(result.payment_expires_at),
                })
        return {"booking": booking_view(db, result)}

    @app.post(
        "/bookings/{booking_id}/payment",
        tags=["payments"],
        response_model=BookingResponse,
    )
    def process_simulated_payment(
        booking_id: int,
        payload: PaymentInput,
        idempotency_key: str = Header(alias="Idempotency-Key", min_length=8, max_length=128),
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        require_role(user, "passenger")
        now = utcnow()
        conflict: tuple[str, str] | None = None
        result: Booking | None = None
        with write_transaction(db):
            expire_pending_bookings(db, now)
            booking = db.get(Booking, booking_id)
            if booking is None or booking.passenger_id != user.id:
                raise api_error("booking_not_found", "Booking was not found", 404)

            prior_event = db.scalar(
                select(PaymentEvent).where(PaymentEvent.idempotency_key == idempotency_key)
            )
            if prior_event is not None:
                if prior_event.booking_id != booking.id:
                    conflict = ("idempotency_key_reused", "Payment key was already used")
                elif prior_event.kind != payload.outcome:
                    conflict = ("idempotency_key_reused", "Payment key was used for another outcome")
                else:
                    result = booking
            elif booking.status == "confirmed" and payload.outcome == "success":
                result = booking
            elif booking.status == "payment_expired" and payload.outcome == "success":
                audit(
                    db,
                    user.id,
                    "late_payment_rejected",
                    "booking",
                    booking.id,
                )
                conflict = ("payment_expired", "This payment hold expired; the late success was ignored")
                result = booking
            elif booking.status != "pending_payment":
                conflict = ("payment_not_pending", "This booking no longer accepts payment")
            elif payload.outcome == "success":
                booking.status = "confirmed"
                booking.payment_status = "succeeded"
                booking.updated_at = now
                db.add(PaymentEvent(
                    booking_id=booking.id,
                    idempotency_key=idempotency_key,
                    kind="success",
                    amount_cents=booking.fare_cents,
                    created_at=now,
                ))
                audit(db, user.id, "payment_succeeded", "booking", booking.id)
                result = booking
            else:
                booking.status = "payment_failed"
                booking.payment_status = "failed"
                booking.updated_at = now
                db.add(PaymentEvent(
                    booking_id=booking.id,
                    idempotency_key=idempotency_key,
                    kind="failure",
                    amount_cents=booking.fare_cents,
                    created_at=now,
                ))
                audit(db, user.id, "payment_failed", "booking", booking.id)
                result = booking
        if conflict is not None:
            raise api_error(conflict[0], conflict[1], 409)
        return {"booking": booking_view(db, result)}

    @app.get("/bookings", tags=["bookings"], response_model=BookingListResponse)
    def list_my_bookings(
        user: User = Depends(current_user), db: Session = Depends(get_db)
    ) -> dict:
        require_role(user, "passenger")
        now = utcnow()
        with write_transaction(db):
            expire_pending_bookings(db, now)
            bookings = db.scalars(
                select(Booking)
                .where(Booking.passenger_id == user.id)
                .order_by(Booking.created_at.desc())
            ).all()
            result = [booking_view(db, booking) for booking in bookings]
        return {"bookings": result}

    @app.post(
        "/bookings/{booking_id}/cancel",
        tags=["bookings"],
        response_model=BookingResponse,
    )
    def cancel_booking(
        booking_id: int,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        require_role(user, "passenger")
        now = utcnow()
        with write_transaction(db):
            expire_pending_bookings(db, now)
            booking = db.get(Booking, booking_id)
            if booking is None or booking.passenger_id != user.id:
                raise api_error("booking_not_found", "Booking was not found", 404)
            departure = db.get(Departure, booking.departure_id)
            if (
                booking.status != "confirmed"
                or departure is None
                or departure.starts_at <= now
                or departure.status not in ("scheduled", "arrived")
            ):
                raise api_error(
                    "cancellation_closed",
                    "Only confirmed bookings can be cancelled before departure and trip start",
                    409,
                )
            booking.status = "cancelled"
            booking.updated_at = now
            if booking.payment_status == "succeeded":
                booking.payment_status = "refunded"
                db.add(PaymentEvent(
                    booking_id=booking.id,
                    idempotency_key=f"refund:passenger:{booking.id}",
                    kind="refund",
                    amount_cents=booking.fare_cents,
                    created_at=now,
                ))
            audit(db, user.id, "booking_cancelled", "booking", booking.id)
        return {"booking": booking_view(db, booking)}

    @app.post(
        "/departures/{departure_id}/status",
        tags=["trips"],
        response_model=DepartureResponse,
    )
    def update_departure_status(
        departure_id: int,
        payload: DepartureStatusInput,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        require_enabled_driver(user)
        now = utcnow()
        with write_transaction(db):
            departure = db.get(Departure, departure_id)
            if departure is None:
                raise api_error("departure_not_found", "Departure was not found", 404)
            if departure.driver_id != user.id:
                raise api_error("forbidden", "Only the assigned driver can update this trip", 403)
            next_status = {
                "scheduled": "arrived",
                "arrived": "in_progress",
                "in_progress": "completed",
            }.get(departure.status)
            if payload.status != next_status:
                raise api_error(
                    "invalid_trip_transition",
                    f"Cannot move a {departure.status} trip to {payload.status}",
                    409,
                )
            if payload.status == "in_progress":
                active_trip = db.scalar(
                    select(Departure.id).where(
                        Departure.driver_id == user.id,
                        Departure.status == "in_progress",
                        Departure.id != departure.id,
                    )
                )
                if active_trip is not None:
                    raise api_error(
                        "driver_trip_in_progress",
                        "Complete the current trip before starting another departure",
                        409,
                    )
            departure.status = payload.status
            audit(db, user.id, f"trip_{payload.status}", "departure", departure.id)
            confirmed = db.scalars(
                select(Booking).where(
                    Booking.departure_id == departure.id,
                    Booking.status == "confirmed",
                )
            ).all()
            message = {
                "arrived": "Your driver has arrived for this trip.",
                "in_progress": "Your MoveMe trip has started.",
                "completed": "Your MoveMe trip is complete.",
            }[payload.status]
            for booking in confirmed:
                notify(db, booking.passenger_id, message)
            result = departure_view(db, departure, now)
        return {"departure": result}

    @app.post(
        "/departures/{departure_id}/cancel",
        tags=["departures"],
        response_model=DepartureCancellationResponse,
    )
    def cancel_departure(
        departure_id: int,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        require_enabled_driver(user)
        now = utcnow()
        with write_transaction(db):
            expire_pending_bookings(db, now)
            departure = db.get(Departure, departure_id)
            if departure is None:
                raise api_error("departure_not_found", "Departure was not found", 404)
            if departure.driver_id != user.id:
                raise api_error("forbidden", "Only the assigned driver can cancel this departure", 403)
            if departure.status not in ("scheduled", "arrived"):
                raise api_error(
                    "departure_started",
                    "Only an unstarted departure can be cancelled",
                    409,
                )
            departure.status = "cancelled"
            bookings = db.scalars(
                select(Booking).where(
                    Booking.departure_id == departure.id,
                    Booking.status.in_(("pending_payment", "confirmed")),
                )
            ).all()
            for booking in bookings:
                was_paid = booking.payment_status == "succeeded"
                booking.status = "cancelled"
                booking.payment_status = "refunded" if was_paid else "cancelled"
                booking.updated_at = now
                if was_paid:
                    db.add(PaymentEvent(
                        booking_id=booking.id,
                        idempotency_key=f"refund:driver:{booking.id}",
                        kind="refund",
                        amount_cents=booking.fare_cents,
                        created_at=now,
                    ))
                notify(
                    db,
                    booking.passenger_id,
                    "Your driver cancelled this departure. "
                    + ("A simulated refund was recorded." if was_paid else
                       "Your pending seat hold was released."),
                )
                audit(db, user.id, "booking_cancelled_by_driver", "booking", booking.id, {
                    "departure_id": departure.id,
                    "refunded": was_paid,
                })
            audit(db, user.id, "departure_cancelled", "departure", departure.id, {
                "affected_bookings": len(bookings)
            })
        return {"departure": departure_view(db, departure, now), "cancelled_bookings": len(bookings)}

    @app.get(
        "/trips/upcoming", tags=["trips"], response_model=TripListResponse
    )
    def upcoming_trips(
        user: User = Depends(current_user), db: Session = Depends(get_db)
    ) -> dict:
        require_role(user, "passenger")
        now = utcnow()
        with write_transaction(db):
            expire_pending_bookings(db, now)
            bookings = db.scalars(
                select(Booking)
                .join(Departure, Booking.departure_id == Departure.id)
                .where(
                    Booking.passenger_id == user.id,
                    Booking.status == "confirmed",
                    Departure.starts_at > now,
                    Departure.status.notin_(("cancelled", "completed")),
                )
                .order_by(Departure.starts_at)
            ).all()
            result = [booking_view(db, booking) for booking in bookings]
        return {"trips": result}

    @app.get(
        "/trips/history", tags=["trips"], response_model=TripListResponse
    )
    def trip_history(
        user: User = Depends(current_user), db: Session = Depends(get_db)
    ) -> dict:
        require_role(user, "passenger")
        now = utcnow()
        bookings = db.scalars(
            select(Booking)
            .join(Departure, Booking.departure_id == Departure.id)
            .where(
                Booking.passenger_id == user.id,
                (Departure.starts_at <= now)
                | Departure.status.in_(("completed", "cancelled"))
                | Booking.status.in_(("cancelled", "payment_failed", "payment_expired")),
            )
            .order_by(Departure.starts_at.desc())
        ).all()
        return {"trips": [booking_view(db, booking) for booking in bookings]}

    @app.get(
        "/notifications", tags=["notifications"], response_model=NotificationListResponse
    )
    def my_notifications(
        user: User = Depends(current_user), db: Session = Depends(get_db)
    ) -> dict:
        notifications = db.scalars(
            select(Notification)
            .where(Notification.user_id == user.id)
            .order_by(Notification.created_at.desc())
            .limit(100)
        ).all()
        return {
            "notifications": [
                {"id": item.id, "message": item.message, "created_at": utc_iso(item.created_at)}
                for item in notifications
            ]
        }

    @app.post(
        "/issues",
        status_code=201,
        tags=["issues"],
        response_model=IssueResponse,
    )
    def report_issue(
        payload: IssueInput,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        now = utcnow()
        with write_transaction(db):
            if payload.departure_id is not None:
                departure = db.get(Departure, payload.departure_id)
                if departure is None:
                    raise api_error("departure_not_found", "Departure was not found", 404)
                if user.role == "passenger":
                    has_booking = db.scalar(
                        select(Booking.id).where(
                            Booking.passenger_id == user.id,
                            Booking.departure_id == departure.id,
                        )
                    ) is not None
                    if not has_booking:
                        raise api_error("departure_not_found", "Departure was not found", 404)
                elif user.role == "driver" and departure.driver_id != user.id:
                    raise api_error("departure_not_found", "Departure was not found", 404)
            issue = Issue(
                reporter_id=user.id,
                departure_id=payload.departure_id,
                description=payload.description,
                status="open",
                created_at=now,
                updated_at=now,
            )
            db.add(issue)
            db.flush()
            audit(db, user.id, "issue_reported", "issue", issue.id)
        return {"issue": issue_view(issue, db)}

    def issue_view(issue: Issue, db: Session) -> dict:
        reporter = db.get(User, issue.reporter_id)
        return {
            "id": issue.id,
            "reporter": reporter.full_name if reporter else "Unavailable",
            "departure_id": issue.departure_id,
            "description": issue.description,
            "status": issue.status,
            "created_at": utc_iso(issue.created_at),
            "updated_at": utc_iso(issue.updated_at),
        }

    @app.get(
        "/admin/issues", tags=["administration"], response_model=IssueListResponse
    )
    def list_issues(
        user: User = Depends(current_user), db: Session = Depends(get_db)
    ) -> dict:
        require_role(user, "admin")
        issues = db.scalars(select(Issue).order_by(Issue.created_at.desc())).all()
        return {"issues": [issue_view(issue, db) for issue in issues]}

    @app.get(
        "/admin/audit", tags=["administration"], response_model=AuditListResponse
    )
    def list_audit_events(
        limit: int = Query(default=100, ge=1, le=500),
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        require_role(user, "admin")
        rows = db.execute(
            select(AuditLog, User.full_name)
            .outerjoin(User, AuditLog.actor_id == User.id)
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .limit(limit)
        ).all()
        return {
            "events": [
                {
                    "id": event.id,
                    "actor_id": event.actor_id,
                    "actor": actor_name,
                    "action": event.action,
                    "entity_type": event.entity_type,
                    "entity_id": event.entity_id,
                    "details": json.loads(event.details),
                    "created_at": utc_iso(event.created_at),
                }
                for event, actor_name in rows
            ]
        }

    @app.patch(
        "/admin/issues/{issue_id}",
        tags=["administration"],
        response_model=IssueResponse,
    )
    def update_issue(
        issue_id: int,
        payload: IssueStatusInput,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        require_role(user, "admin")
        now = utcnow()
        with write_transaction(db):
            issue = db.get(Issue, issue_id)
            if issue is None:
                raise api_error("issue_not_found", "Issue was not found", 404)
            previous = issue.status
            issue.status = payload.status
            issue.updated_at = now
            audit(db, user.id, "issue_status_changed", "issue", issue.id, {
                "from": previous,
                "to": issue.status,
            })
        return {"issue": issue_view(issue, db)}

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(Path(__file__).parent / "static" / "index.html")

    app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")

    def custom_openapi() -> dict:
        if app.openapi_schema is not None:
            return app.openapi_schema
        schema = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
        )
        schema["components"]["schemas"]["MoveMeErrorResponse"] = {
            "type": "object",
            "required": ["error"],
            "properties": {
                "error": {
                    "type": "object",
                    "required": ["code", "message"],
                    "properties": {
                        "code": {"type": "string"},
                        "message": {"type": "string"},
                        "fields": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "required": ["field", "message"],
                                "properties": {
                                    "field": {"type": "string"},
                                    "message": {"type": "string"},
                                },
                            },
                        },
                    },
                }
            },
        }
        error_schema = {"$ref": "#/components/schemas/MoveMeErrorResponse"}
        for path, path_item in schema["paths"].items():
            if path in ("/", "/health") or path.startswith("/static/"):
                continue
            for operation in path_item.values():
                if not isinstance(operation, dict) or "responses" not in operation:
                    continue
                responses = operation["responses"]
                for code, description in (
                    ("401", "Missing or invalid bearer access token"),
                    ("403", "The authenticated role or ownership does not permit this action"),
                    ("404", "The requested resource was not found"),
                    ("409", "The requested state change conflicts with current availability or state"),
                ):
                    responses.setdefault(
                        code,
                        {
                            "description": description,
                            "content": {"application/json": {"schema": error_schema}},
                        },
                    )
                responses["422"] = {
                    "description": "Invalid request fields or state",
                    "content": {"application/json": {"schema": error_schema}},
                }
        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi
    return app


app = create_app()
