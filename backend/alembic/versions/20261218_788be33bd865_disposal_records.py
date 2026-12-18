"""asset disposal forms

Revision ID: 788be33bd865
Revises: d3e8f1a6b294
Create Date: 2026-12-18
"""
from alembic import op
import sqlalchemy as sa

revision = "788be33bd865"
down_revision = "d3e8f1a6b294"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "disposal_records",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("ref_no", sa.String(30), nullable=False, unique=True),
        sa.Column("dept", sa.String(4), nullable=False),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("netbox_device_id", sa.Integer(), nullable=False),
        sa.Column("device", sa.Text(), nullable=False),
        sa.Column("form", sa.Text(), nullable=False),
        sa.Column("prev_status", sa.String(30), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("signed_attachment_id", sa.Integer(), nullable=True),
        sa.Column("signed_url", sa.String(1000), nullable=True),
        sa.Column("signed_uploaded_by", sa.String(100), nullable=True),
        sa.Column("signed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("dept", "year", "seq", name="uq_disposal_number"),
    )
    op.create_index("ix_disposal_records_netbox_device_id", "disposal_records", ["netbox_device_id"])


def downgrade():
    op.drop_index("ix_disposal_records_netbox_device_id", table_name="disposal_records")
    op.drop_table("disposal_records")
