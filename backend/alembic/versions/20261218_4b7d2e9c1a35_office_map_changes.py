"""office map: grid placement + change log

Revision ID: 4b7d2e9c1a35
Revises: 788be33bd865
"""
import sqlalchemy as sa
from alembic import op

revision = "4b7d2e9c1a35"
down_revision = "788be33bd865"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("office_map_items", sa.Column("grid_row", sa.Integer(), nullable=True))
    op.add_column("office_map_items", sa.Column("grid_col", sa.Integer(), nullable=True))
    op.create_table(
        "office_map_changes",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("area_id", sa.Integer(), sa.ForeignKey("office_map_areas.id", ondelete="SET NULL"), nullable=True),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("error", sa.String(500), nullable=True),
        sa.Column("revert_of", sa.Integer(), nullable=True),
        sa.Column("proposed_by", sa.String(100), nullable=False),
        sa.Column("proposed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("decided_by", sa.String(100), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_office_map_changes_status", "office_map_changes", ["status"])


def downgrade() -> None:
    op.drop_index("ix_office_map_changes_status", table_name="office_map_changes")
    op.drop_table("office_map_changes")
    op.drop_column("office_map_items", "grid_col")
    op.drop_column("office_map_items", "grid_row")
