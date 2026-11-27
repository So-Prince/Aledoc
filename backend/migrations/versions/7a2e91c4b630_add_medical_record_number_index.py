
"""Add normalized hospital-specific MRN uniqueness index.

Revision ID: 7a2e91c4b630
Revises: 396c7d9be062
"""

from alembic import op
import sqlalchemy as sa


revision = "7a2e91c4b630"
down_revision = "396c7d9be062"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index(
        "uq_patient_hospital_mrn_normalized",
        "patient_hospital_links",
        [
            "hospital_id",
            sa.text("lower(trim(local_patient_id))"),
        ],
        unique=True,
        postgresql_where=sa.text(
            "local_patient_id IS NOT NULL AND trim(local_patient_id) <> ''"
        ),
        sqlite_where=sa.text(
            "local_patient_id IS NOT NULL AND trim(local_patient_id) <> ''"
        ),
    )


def downgrade():
    op.drop_index(
        "uq_patient_hospital_mrn_normalized",
        table_name="patient_hospital_links",
    )
