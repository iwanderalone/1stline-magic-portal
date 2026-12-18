"""office map: group titles renamed on the map

Revision ID: 9e1f6a2b7c48
Revises: 4b7d2e9c1a35
"""
import sqlalchemy as sa
from alembic import op

revision = "9e1f6a2b7c48"
down_revision = "4b7d2e9c1a35"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("office_map_areas", sa.Column("zone_titles", sa.Text(), nullable=False, server_default="{}"))


def downgrade() -> None:
    op.drop_column("office_map_areas", "zone_titles")
