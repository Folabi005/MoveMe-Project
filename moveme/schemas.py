from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RegisterInput(InputModel):
    full_name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=5, max_length=254)
    phone: str = Field(min_length=5, max_length=32)
    password: str = Field(min_length=12, max_length=128)
    role: Literal["passenger", "driver"]

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        normalized = value.casefold()
        if normalized.count("@") != 1 or "." not in normalized.rsplit("@", 1)[1]:
            raise ValueError("Enter a valid email address")
        return normalized


class LoginInput(InputModel):
    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.casefold()


class VehicleInput(InputModel):
    description: str = Field(min_length=2, max_length=160)
    registration_identifier: str = Field(min_length=2, max_length=32)
    capacity: int = Field(gt=0, le=100)


class RouteInput(InputModel):
    origin: str = Field(min_length=2, max_length=120)
    destination: str = Field(min_length=2, max_length=120)
    duration_minutes: int = Field(gt=0, le=1440)
    solo_fare_cents: int = Field(gt=0, le=100_000_000)
    pooled_fare_cents: int = Field(gt=0, le=100_000_000)


class RouteUpdateInput(InputModel):
    origin: str | None = Field(default=None, min_length=2, max_length=120)
    destination: str | None = Field(default=None, min_length=2, max_length=120)
    duration_minutes: int | None = Field(default=None, gt=0, le=1440)
    solo_fare_cents: int | None = Field(default=None, gt=0, le=100_000_000)
    pooled_fare_cents: int | None = Field(default=None, gt=0, le=100_000_000)
    enabled: bool | None = None


class DriverAccessInput(InputModel):
    enabled: bool


class DepartureInput(InputModel):
    route_id: int = Field(gt=0)
    starts_at: datetime
    mode: Literal["solo", "pooled"]


class PaymentInput(InputModel):
    outcome: Literal["success", "failure"]


class DepartureStatusInput(InputModel):
    status: Literal["arrived", "in_progress", "completed"]


class IssueInput(InputModel):
    description: str = Field(min_length=5, max_length=2000)
    departure_id: int | None = Field(default=None, gt=0)


class IssueStatusInput(InputModel):
    status: Literal["open", "in_review", "resolved"]


class UserView(BaseModel):
    id: int
    full_name: str
    email: str
    phone: str
    role: str
    enabled: bool


class AuthResponse(BaseModel):
    access_token: str
    token_type: str
    expires_in: int
    user: UserView


class UserResponse(BaseModel):
    user: UserView


class DriverResponse(BaseModel):
    driver: UserView


class VehicleView(BaseModel):
    id: int
    description: str
    registration_identifier: str
    capacity: int


class VehicleResponse(BaseModel):
    vehicle: VehicleView


class MyVehicleResponse(BaseModel):
    vehicle: VehicleView | None


class RouteView(BaseModel):
    id: int
    origin: str
    destination: str
    duration_minutes: int
    solo_fare_cents: int
    pooled_fare_cents: int
    enabled: bool


class RouteResponse(BaseModel):
    route: RouteView


class RouteListResponse(BaseModel):
    routes: list[RouteView]


class DriverListItem(UserView):
    has_vehicle: bool


class DriverListResponse(BaseModel):
    drivers: list[DriverListItem]


class DepartureView(BaseModel):
    id: int
    route_id: int
    origin: str
    destination: str
    starts_at: str
    ends_at: str
    duration_minutes: int
    mode: str
    capacity: int
    available_capacity: int
    fare_cents: int
    status: str
    driver: str


class DepartureResponse(BaseModel):
    departure: DepartureView


class DepartureListResponse(BaseModel):
    departures: list[DepartureView]


class DepartureSearchResponse(DepartureListResponse):
    available: bool


class DepartureCancellationResponse(DepartureResponse):
    cancelled_bookings: int


class PassengerView(BaseModel):
    booking_id: int
    full_name: str
    phone: str
    fare_cents: int


class PassengerListResponse(BaseModel):
    passengers: list[PassengerView]


class BookingView(BaseModel):
    id: int
    departure_id: int
    origin: str
    destination: str
    departure_time: str | None
    departure_status: str
    mode: str
    fare_cents: int
    status: str
    payment_status: str
    payment_expires_at: str
    created_at: str


class BookingResponse(BaseModel):
    booking: BookingView


class BookingListResponse(BaseModel):
    bookings: list[BookingView]


class TripListResponse(BaseModel):
    trips: list[BookingView]


class NotificationView(BaseModel):
    id: int
    message: str
    created_at: str


class NotificationListResponse(BaseModel):
    notifications: list[NotificationView]


class IssueView(BaseModel):
    id: int
    reporter: str
    departure_id: int | None
    description: str
    status: str
    created_at: str
    updated_at: str


class IssueResponse(BaseModel):
    issue: IssueView


class IssueListResponse(BaseModel):
    issues: list[IssueView]


class AuditEventView(BaseModel):
    id: int
    actor_id: int | None
    actor: str | None
    action: str
    entity_type: str
    entity_id: int
    details: dict[str, object]
    created_at: str


class AuditListResponse(BaseModel):
    events: list[AuditEventView]


class HealthResponse(BaseModel):
    status: str
