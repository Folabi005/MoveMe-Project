import os
from datetime import UTC, datetime

from sqlalchemy import select

from moveme.config import load_settings
from moveme.database import create_database
from moveme.models import User
from moveme.security import hash_password


def main() -> None:
    settings = load_settings()
    admin_email = os.getenv("MOVEME_ADMIN_EMAIL", "").strip().casefold()
    admin_password = os.getenv("MOVEME_ADMIN_PASSWORD", "")
    demo_password = os.getenv("MOVEME_DEMO_PASSWORD", "")
    if not admin_email or len(admin_password) < 12:
        raise SystemExit(
            "Set MOVEME_ADMIN_EMAIL and a MOVEME_ADMIN_PASSWORD of at least 12 characters"
        )
    if demo_password and len(demo_password) < 12:
        raise SystemExit("MOVEME_DEMO_PASSWORD must contain at least 12 characters")

    engine, session_factory = create_database(settings.database_url)
    session = session_factory()
    try:
        accounts = [
            {
                "full_name": "MoveMe Administrator",
                "email": admin_email,
                "phone": "+00000000000",
                "password": admin_password,
                "role": "admin",
            }
        ]
        if demo_password:
            accounts.extend(
                [
                    {
                        "full_name": "Demo Passenger",
                        "email": "passenger@moveme.test",
                        "phone": "+2348000000001",
                        "password": demo_password,
                        "role": "passenger",
                    },
                    {
                        "full_name": "Demo Driver",
                        "email": "driver@moveme.test",
                        "phone": "+2348000000002",
                        "password": demo_password,
                        "role": "driver",
                    },
                ]
            )
        created = []
        for account in accounts:
            email = account["email"]
            user = session.scalar(select(User).where(User.email == email))
            if user is None:
                session.add(
                    User(
                        full_name=account["full_name"],
                        email=email,
                        phone=account["phone"],
                        password_hash=hash_password(account["password"]),
                        role=account["role"],
                        enabled=True,
                        created_at=datetime.now(UTC).replace(tzinfo=None),
                    )
                )
                created.append(email)
        session.commit()
        print(f"Created accounts: {', '.join(created) if created else 'none (already exist)'}")
        if demo_password:
            print("Demo accounts: passenger@moveme.test and driver@moveme.test")
            print("The demo password is read from MOVEME_DEMO_PASSWORD; it is not printed.")
        else:
            print("Set MOVEME_DEMO_PASSWORD to also create passenger and driver demo accounts.")
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
        engine.dispose()


if __name__ == "__main__":
    main()
