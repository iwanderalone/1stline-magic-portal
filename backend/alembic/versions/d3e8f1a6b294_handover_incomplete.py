"""handovers may be saved before the employee or signer is known

Revision ID: d3e8f1a6b294
Revises: c5d6e7f8a9b0
Branch labels: None
Depends on: None

"""
from alembic import op
import sqlalchemy as sa

revision = 'd3e8f1a6b294'
down_revision = 'c5d6e7f8a9b0'
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column('handover_records', 'employee_contact_id', existing_type=sa.Integer(), nullable=True)
    op.add_column('handover_records', sa.Column('form', sa.Text(), nullable=True))


def downgrade():
    op.drop_column('handover_records', 'form')
    # Handovers with no employee cannot exist in the old schema.
    op.execute("DELETE FROM handover_records WHERE employee_contact_id IS NULL")
    op.alter_column('handover_records', 'employee_contact_id', existing_type=sa.Integer(), nullable=False)
