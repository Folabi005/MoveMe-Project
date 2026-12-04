import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    database_url: str
    secret_key: str
    token_expiry_minutes: int
    payment_hold_minutes: int
    cors_origins: tuple[str, ...]
    environment: str


def load_settings() -> Settings:
    load_dotenv()
    return Settings(
        database_url=os.getenv("MOVEME_DATABASE_URL", "sqlite:///./data/moveme.db"),
        secret_key=os.getenv("MOVEME_SECRET_KEY", "dev-only-change-me"),
        token_expiry_minutes=int(os.getenv("MOVEME_TOKEN_EXPIRY_MINUTES", "60")),
        payment_hold_minutes=int(os.getenv("MOVEME_PAYMENT_HOLD_MINUTES", "5")),
        cors_origins=tuple(
            origin.strip()
            for origin in os.getenv("MOVEME_CORS_ORIGINS", "").split(",")
            if origin.strip()
        ),
        environment=os.getenv("MOVEME_ENVIRONMENT", "development"),
    )
