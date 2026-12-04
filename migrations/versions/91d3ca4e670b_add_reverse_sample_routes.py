"""Add reverse routes for the Nigeria sample catalogue.

Revision ID: 91d3ca4e670b
Revises: 8b7c61d04a2f
Create Date: 2026-11-25 14:35:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "91d3ca4e670b"
down_revision: Union[str, None] = "8b7c61d04a2f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


SAMPLE_HUBS = (
    "Lagos",
    "Abuja",
    "Kano",
    "Port Harcourt",
    "Enugu",
    "Ibadan",
    "Kaduna",
    "Benin City",
)


def upgrade() -> None:
    routes = sa.table(
        "routes",
        sa.column("id", sa.Integer),
        sa.column("origin", sa.String),
        sa.column("destination", sa.String),
        sa.column("duration_minutes", sa.Integer),
        sa.column("solo_fare_cents", sa.Integer),
        sa.column("pooled_fare_cents", sa.Integer),
        sa.column("enabled", sa.Boolean),
        sa.column("created_at", sa.DateTime),
    )
    connection = op.get_bind()
    samples = connection.execute(
        sa.select(
            routes.c.origin,
            routes.c.destination,
            routes.c.duration_minutes,
            routes.c.solo_fare_cents,
            routes.c.pooled_fare_cents,
            routes.c.enabled,
        ).where(routes.c.origin.in_(SAMPLE_HUBS))
    ).all()
    for sample in samples:
        reverse_exists = connection.execute(
            sa.select(routes.c.id)
            .where(
                routes.c.origin == sample.destination,
                routes.c.destination == sample.origin,
            )
            .limit(1)
        ).first()
        if reverse_exists is None:
            connection.execute(
                routes.insert().values(
                    origin=sample.destination,
                    destination=sample.origin,
                    duration_minutes=sample.duration_minutes,
                    solo_fare_cents=sample.solo_fare_cents,
                    pooled_fare_cents=sample.pooled_fare_cents,
                    enabled=sample.enabled,
                    created_at=sa.func.current_timestamp(),
                )
            )


def downgrade() -> None:
    pass
