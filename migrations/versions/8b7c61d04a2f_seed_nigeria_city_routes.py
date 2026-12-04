"""Seed common intercity route examples across Nigeria.

Revision ID: 8b7c61d04a2f
Revises: 41d2a30b9c84
Create Date: 2026-11-25 14:30:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "8b7c61d04a2f"
down_revision: Union[str, None] = "41d2a30b9c84"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


ROUTES = [
    ("Lagos", "Abuja", 600, 60000, 18000),
    ("Lagos", "Ibadan", 150, 18000, 6000),
    ("Lagos", "Abeokuta", 120, 16000, 5500),
    ("Lagos", "Akure", 300, 30000, 10000),
    ("Lagos", "Benin City", 330, 35000, 12000),
    ("Lagos", "Ilorin", 270, 28000, 9500),
    ("Lagos", "Osogbo", 240, 26000, 9000),
    ("Lagos", "Lokoja", 420, 40000, 14000),
    ("Lagos", "Port Harcourt", 600, 55000, 18000),
    ("Lagos", "Enugu", 510, 48000, 16000),
    ("Lagos", "Owerri", 480, 45000, 15000),
    ("Lagos", "Warri", 450, 42000, 14000),
    ("Lagos", "Uyo", 600, 55000, 18000),
    ("Lagos", "Ado Ekiti", 360, 34000, 11500),
    ("Lagos", "Kaduna", 630, 62000, 20000),
    ("Abuja", "Kaduna", 180, 18000, 6000),
    ("Abuja", "Kano", 330, 32000, 10500),
    ("Abuja", "Jos", 270, 26000, 9000),
    ("Abuja", "Minna", 150, 16000, 5500),
    ("Abuja", "Lokoja", 210, 22000, 7500),
    ("Abuja", "Lafia", 150, 16000, 5500),
    ("Abuja", "Makurdi", 240, 24000, 8000),
    ("Abuja", "Bauchi", 300, 30000, 10000),
    ("Abuja", "Gombe", 450, 40000, 14000),
    ("Abuja", "Enugu", 510, 48000, 16000),
    ("Abuja", "Port Harcourt", 570, 52000, 17500),
    ("Abuja", "Sokoto", 540, 50000, 17000),
    ("Kano", "Kaduna", 210, 20000, 7000),
    ("Kano", "Katsina", 210, 20000, 7000),
    ("Kano", "Jos", 300, 28000, 9500),
    ("Kano", "Maiduguri", 390, 36000, 12000),
    ("Kano", "Sokoto", 420, 38000, 13000),
    ("Port Harcourt", "Uyo", 120, 16000, 5500),
    ("Port Harcourt", "Calabar", 210, 22000, 7500),
    ("Port Harcourt", "Owerri", 120, 16000, 5500),
    ("Port Harcourt", "Enugu", 180, 20000, 7000),
    ("Port Harcourt", "Aba", 90, 14000, 5000),
    ("Port Harcourt", "Yenagoa", 150, 18000, 6000),
    ("Port Harcourt", "Benin City", 330, 32000, 11000),
    ("Enugu", "Onitsha", 90, 14000, 5000),
    ("Enugu", "Awka", 75, 12000, 4500),
    ("Enugu", "Abakaliki", 90, 14000, 5000),
    ("Enugu", "Owerri", 120, 16000, 5500),
    ("Enugu", "Aba", 150, 18000, 6000),
    ("Enugu", "Asaba", 150, 18000, 6000),
    ("Ibadan", "Osogbo", 90, 14000, 5000),
    ("Ibadan", "Akure", 150, 18000, 6000),
    ("Ibadan", "Ilorin", 180, 20000, 7000),
    ("Ibadan", "Benin City", 240, 26000, 9000),
    ("Kaduna", "Zaria", 60, 12000, 4500),
    ("Kaduna", "Sokoto", 360, 34000, 11500),
    ("Benin City", "Onitsha", 150, 18000, 6000),
    ("Benin City", "Warri", 150, 18000, 6000),
]


def upgrade() -> None:
    routes = sa.table(
        "routes",
        sa.column("origin", sa.String),
        sa.column("destination", sa.String),
        sa.column("duration_minutes", sa.Integer),
        sa.column("solo_fare_cents", sa.Integer),
        sa.column("pooled_fare_cents", sa.Integer),
        sa.column("enabled", sa.Boolean),
        sa.column("created_at", sa.DateTime),
    )
    connection = op.get_bind()
    bidirectional_routes = ROUTES + [
        (destination, origin, duration, solo_fare, pooled_fare)
        for origin, destination, duration, solo_fare, pooled_fare in ROUTES
    ]
    for origin, destination, duration, solo_fare, pooled_fare in bidirectional_routes:
        exists = connection.execute(
            sa.select(routes.c.origin)
            .where(
                routes.c.origin == origin,
                routes.c.destination == destination,
            )
            .limit(1)
        ).first()
        if exists is None:
            connection.execute(
                routes.insert().values(
                    origin=origin,
                    destination=destination,
                    duration_minutes=duration,
                    solo_fare_cents=solo_fare * 100,
                    pooled_fare_cents=pooled_fare * 100,
                    enabled=True,
                    created_at=sa.func.current_timestamp(),
                )
            )


def downgrade() -> None:
    pass
