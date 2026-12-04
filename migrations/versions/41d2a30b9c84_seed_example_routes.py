"""Seed example routes for a fresh MoveMe installation.

Revision ID: 41d2a30b9c84
Revises: e5f456cd6119
Create Date: 2026-11-25 14:25:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "41d2a30b9c84"
down_revision: Union[str, None] = "e5f456cd6119"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    route_table = sa.table(
        "routes",
        sa.column("origin", sa.String),
        sa.column("destination", sa.String),
        sa.column("duration_minutes", sa.Integer),
        sa.column("solo_fare_cents", sa.Integer),
        sa.column("pooled_fare_cents", sa.Integer),
        sa.column("enabled", sa.Boolean),
        sa.column("created_at", sa.DateTime),
    )
    lookup_table = sa.table(
        "routes",
        sa.column("origin", sa.String),
        sa.column("destination", sa.String),
    )
    connection = op.get_bind()
    examples = [
        {
            "origin": "Central Station",
            "destination": "Airport",
            "duration_minutes": 60,
            "solo_fare_cents": 1_200_000,
            "pooled_fare_cents": 350_000,
            "enabled": True,
            "created_at": sa.func.current_timestamp(),
        },
        {
            "origin": "Central Station",
            "destination": "University District",
            "duration_minutes": 35,
            "solo_fare_cents": 700_000,
            "pooled_fare_cents": 220_000,
            "enabled": True,
            "created_at": sa.func.current_timestamp(),
        },
        {
            "origin": "Central Station",
            "destination": "Business District",
            "duration_minutes": 25,
            "solo_fare_cents": 500_000,
            "pooled_fare_cents": 180_000,
            "enabled": True,
            "created_at": sa.func.current_timestamp(),
        },
    ]
    for example in examples:
        exists = connection.execute(
            sa.select(lookup_table.c.origin)
            .where(
                lookup_table.c.origin == example["origin"],
                lookup_table.c.destination == example["destination"],
            )
            .limit(1)
        ).first()
        if exists is None:
            connection.execute(route_table.insert().values(**example))


def downgrade() -> None:
    # Keep configured route data when rolling back an application revision.
    pass
