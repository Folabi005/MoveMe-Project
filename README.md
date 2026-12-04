# MoveMe

MoveMe is a role-based ride-booking service for fixed pickup/drop-off routes. It supports solo and pooled departures, simulated payments, driver trip progress, in-app notifications, operational issue tracking, and an API-backed web interface.

## Requirements

- Python 3.12 or newer
- SQLite for a single-instance deployment (SQLite WAL and a persistent writable data directory)
- Docker for container deployment, if desired

The API schema is available at `/docs` (Swagger UI) and `/openapi.json`; `/redoc` is also enabled by FastAPI.

## Local setup

From the project directory, create and activate a virtual environment and install the app with its test dependencies:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[test]"
Copy-Item .env.example .env
```

Set a private, random `MOVEME_SECRET_KEY` in `.env` (for example, generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"`). Set `MOVEME_DATABASE_URL` if you want the SQLite file somewhere other than `./data/moveme.db`.

Apply database migrations:

```powershell
alembic upgrade head
```

Create an administrator, and optionally passenger and driver demo accounts, by setting `MOVEME_ADMIN_EMAIL`, `MOVEME_ADMIN_PASSWORD`, and (if desired) `MOVEME_DEMO_PASSWORD` in `.env`, then running:

```powershell
python -m moveme.bootstrap
```

Both passwords must be at least 12 characters. Demo account emails are `passenger@moveme.test` and `driver@moveme.test`; they share the password provided through `MOVEME_DEMO_PASSWORD`. The bootstrap command never prints passwords. It creates accounts only when they don't already exist. Demo accounts are not created unless you explicitly set the demo password.

Start the application:

```powershell
uvicorn moveme.main:app --reload
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). Migrations add editable examples for major intercity corridors across Nigeria in both directions. Passengers can type any origin and destination or choose from city suggestions; search checks the configured route catalogue. Sample durations and fares are illustrative only. Administrators can edit/disable routes or add any other city pair with an approved fixed duration and fares. An unconfigured pair cannot have bookable departures until an administrator adds it. A driver must register or use the demo driver account, add a vehicle, and be enabled by an administrator before publishing.

## Configuration

| Variable | Purpose | Default |
|---|---|---|
| `MOVEME_ENVIRONMENT` | Set to `production` to require an explicit signing secret | `development` |
| `MOVEME_DATABASE_URL` | SQLAlchemy database URL | `sqlite:///./data/moveme.db` |
| `MOVEME_SECRET_KEY` | HMAC key for signed access tokens; use a unique secret in every environment | Development-only placeholder |
| `MOVEME_TOKEN_EXPIRY_MINUTES` | Access-token lifetime | `60` |
| `MOVEME_PAYMENT_HOLD_MINUTES` | Seat-hold lifetime for pending simulated payments | `5` |
| `MOVEME_CORS_ORIGINS` | Optional comma-separated trusted browser origins | Empty (same-origin only) |
| `MOVEME_ADMIN_EMAIL` | Admin account email for the bootstrap command | Not set |
| `MOVEME_ADMIN_PASSWORD` | Admin password for the bootstrap command (12+ characters) | Not set |
| `MOVEME_DEMO_PASSWORD` | Optional shared password for the passenger and driver demo accounts (12+ characters) | Not set |

Settings are read from environment variables and, when present, `.env`. Never commit `.env` or use the development signing key in a shared environment.

## Database migrations

Schema changes are managed with Alembic. After changing models, create and inspect a revision, then apply it:

```powershell
alembic revision --autogenerate -m "describe the schema change"
alembic upgrade head
```

The application does not create or alter the database schema on startup. Apply migrations before starting it. Back up the SQLite file before applying production migrations.

## Main API flow

All authenticated endpoints use `Authorization: Bearer <access_token>`. Register a passenger or driver with `POST /auth/register`, then exchange credentials using `POST /auth/login`.

Example requests:

```http
POST /auth/login
Content-Type: application/json

{"email":"passenger@moveme.test","password":"<your-demo-password>"}
```

```http
GET /departures/search?route_id=1&mode=pooled&timing=immediate
Authorization: Bearer <access_token>
```

`timing=immediate` returns only departures in the next 15 minutes. `timing=scheduled` returns later departures; optional `after` is an ISO-8601 timestamp with timezone. Responses include `available` and `available_capacity`, and return an empty array when no departures match.

Create a booking with a fresh idempotency key:

```http
POST /bookings?departure_id=1
Authorization: Bearer <access_token>
Idempotency-Key: booking-attempt-unique-001
```

The response starts as `pending_payment` and holds capacity for five minutes. Complete the simulator step with a new idempotency key:

```http
POST /bookings/1/payment
Authorization: Bearer <access_token>
Idempotency-Key: payment-attempt-unique-001
Content-Type: application/json

{"outcome":"success"}
```

Use `"failure"` to simulate a decline. Repeating the same booking request with its original key returns that booking rather than creating another. Duplicate successful payment callbacks do not charge again; a success arriving after expiry is rejected and recorded. An expired hold is released on the next search or booking-related request.

Passenger endpoints include `/trips/upcoming`, `/trips/history`, `/bookings`, `/notifications`, and `/bookings/{id}/cancel`. Driver endpoints include `/vehicles/me`, `/departures`, `/departures/mine`, `/departures/{id}/passengers`, `/departures/{id}/status`, and `/departures/{id}/cancel`. Administrators manage route fares and driver access under `/admin`, review reported issues at `/admin/issues`, and inspect actor/time audit records at `/admin/audit`. Role restrictions and request/response shapes are specified in OpenAPI.

Application errors use a consistent JSON shape, for example:

```json
{
  "error": {
    "code": "no_capacity",
    "message": "No seats are available on this departure"
  }
}
```

Invalid request fields return `422` with `error.code` set to `validation_error` and a `fields` array. Authentication failures return `401`; role/ownership failures return `403`; unavailable resources return `404`; invalid state changes and capacity conflicts return `409`.

## Business rules

- Published departures copy route points, duration, fare, vehicle capacity, and mode. Later route edits do not change existing departures or bookings.
- Fare values are stored as integer kobo (`*_cents`) and configured in naira in the web interface. Pooled fares are per passenger seat.
- Timetable overlap uses half-open intervals: adjacent departures may meet at an endpoint. Cancelled departures no longer block a timetable slot. A driver with another trip `in_progress` cannot start a second one.
- A solo departure permits one booking total; a pooled booking uses one seat. The SQLite write transaction serializes concurrent reservation attempts and the database enforces one active booking per passenger/departure.
- Passengers can cancel only a confirmed booking before the planned start and before trip progress begins. Drivers can cancel an unstarted departure; affected passengers get in-app notifications and successful payments get one simulated refund record.
- Important account, route, departure, booking, payment, trip, cancellation, and issue status changes are stored with actor and timestamp in `audit_logs`.

Payments and refunds are simulations only; the payment outcome is selected in the UI or API. Pending payments are expired lazily during booking/search requests, so no external scheduler is required.

## Tests

Run the business-rule and API tests with:

```powershell
pytest
```

The test suite includes a simultaneous final-seat reservation test against SQLite.

## Container deployment

Build and run the provided Docker image with a persistent data volume and production secrets:

```powershell
docker build -t moveme .
docker run --name moveme -p 8000:8000 `
  -e MOVEME_SECRET_KEY="<unique-random-secret>" `
  -e MOVEME_ADMIN_EMAIL="admin@example.com" `
  -e MOVEME_ADMIN_PASSWORD="<strong-password>" `
  -e MOVEME_ENVIRONMENT="production" `
  -v moveme-data:/data moveme
```

The container applies Alembic migrations before starting Uvicorn. Run `docker exec moveme python -m moveme.bootstrap` once with the same admin/demo environment variables to create accounts. Configure the hosting provider's persistent volume at `/data`, retain backups, and terminate TLS at the provider or a trusted reverse proxy. Do not scale multiple app instances against a shared SQLite file; use a transactional database and an appropriate concurrency strategy before horizontal scaling.

Or use the provided Compose service:

```powershell
$env:MOVEME_SECRET_KEY="<unique-random-secret>"
$env:MOVEME_ADMIN_EMAIL="admin@example.com"
$env:MOVEME_ADMIN_PASSWORD="<strong-password>"
docker compose up --build -d
docker compose exec moveme python -m moveme.bootstrap
```

This workspace does not contain hosting credentials, so no shared test environment has been deployed.
