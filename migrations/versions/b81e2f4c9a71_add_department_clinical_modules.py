"""Add department clinical module record envelope and event history.

Revision ID: b81e2f4c9a71
Revises: 7a2e91c4b630
"""

from alembic import op
import sqlalchemy as sa


revision = "b81e2f4c9a71"
down_revision = "7a2e91c4b630"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "clinical_module_records",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("hospital_id", sa.Integer(), nullable=False),
        sa.Column("module_code", sa.String(length=30), nullable=False),
        sa.Column("record_type", sa.String(length=50), nullable=False),
        sa.Column("department_id", sa.Integer(), nullable=False),
        sa.Column("patient_hospital_link_id", sa.Integer(), nullable=True),
        sa.Column("encounter_id", sa.Integer(), nullable=True),
        sa.Column("service_request_id", sa.Integer(), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=False),
        sa.Column("assigned_to_user_id", sa.Integer(), nullable=True),
        sa.Column("verified_by_user_id", sa.Integer(), nullable=True),
        sa.Column("title", sa.String(length=180), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("priority", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("verified_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["hospital_id"], ["hospitals.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["department_id", "hospital_id"],
            ["departments.id", "departments.hospital_id"],
            name="fk_clinical_module_record_department_hospital",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["patient_hospital_link_id", "hospital_id"],
            ["patient_hospital_links.id", "patient_hospital_links.hospital_id"],
            name="fk_clinical_module_record_patient_hospital",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["encounter_id", "patient_hospital_link_id", "hospital_id"],
            [
                "patient_encounters.id",
                "patient_encounters.patient_hospital_link_id",
                "patient_encounters.hospital_id",
            ],
            name="fk_clinical_module_record_encounter_patient_hospital",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["service_request_id", "hospital_id"],
            ["service_requests.id", "service_requests.hospital_id"],
            name="fk_clinical_module_record_request_hospital",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["assigned_to_user_id"], ["users.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["verified_by_user_id"], ["users.id"],
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint(
            "id", "hospital_id",
            name="uq_clinical_module_record_id_hospital",
        ),
        sa.CheckConstraint(
            "module_code IN ('doctors', 'nursing', 'laboratory', 'pharmacy', "
            "'radiology', 'blood_bank', 'physiotherapy', 'theatre', 'emergency')",
            name="ck_clinical_module_record_module",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'submitted', 'in_progress', 'verified', "
            "'completed', 'cancelled', 'rejected')",
            name="ck_clinical_module_record_status",
        ),
        sa.CheckConstraint(
            "priority IN ('low', 'normal', 'high', 'urgent')",
            name="ck_clinical_module_record_priority",
        ),
        sa.CheckConstraint(
            "encounter_id IS NULL OR patient_hospital_link_id IS NOT NULL",
            name="ck_clinical_module_record_encounter_patient",
        ),
    )
    op.create_index(
        "ix_clinical_module_records_hospital_id",
        "clinical_module_records",
        ["hospital_id"],
    )
    op.create_index(
        "ix_clinical_module_records_patient_hospital_link_id",
        "clinical_module_records",
        ["patient_hospital_link_id"],
    )
    op.create_index(
        "ix_clinical_module_records_encounter_id",
        "clinical_module_records",
        ["encounter_id"],
    )
    op.create_index(
        "ix_clinical_module_records_service_request_id",
        "clinical_module_records",
        ["service_request_id"],
    )
    op.create_index(
        "ix_clinical_module_records_created_by_user_id",
        "clinical_module_records",
        ["created_by_user_id"],
    )
    op.create_index(
        "ix_clinical_module_records_hospital_module_department",
        "clinical_module_records",
        ["hospital_id", "module_code", "department_id"],
    )
    op.create_index(
        "ix_clinical_module_records_patient_created",
        "clinical_module_records",
        ["patient_hospital_link_id", "created_at"],
    )

    op.create_table(
        "clinical_module_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("hospital_id", sa.Integer(), nullable=False),
        sa.Column("record_id", sa.Integer(), nullable=False),
        sa.Column("actor_user_id", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=50), nullable=False),
        sa.Column("previous_status", sa.String(length=30), nullable=True),
        sa.Column("new_status", sa.String(length=30), nullable=True),
        sa.Column("note", sa.String(length=1000), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["hospital_id"], ["hospitals.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["record_id", "hospital_id"],
            ["clinical_module_records.id", "clinical_module_records.hospital_id"],
            name="fk_clinical_module_event_record_hospital",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"], ["users.id"],
            ondelete="RESTRICT",
        ),
    )
    op.create_index(
        "ix_clinical_module_events_hospital_id",
        "clinical_module_events",
        ["hospital_id"],
    )
    op.create_index(
        "ix_clinical_module_events_record_id",
        "clinical_module_events",
        ["record_id"],
    )
    op.create_index(
        "ix_clinical_module_events_actor_user_id",
        "clinical_module_events",
        ["actor_user_id"],
    )


def downgrade():
    raise RuntimeError(
        "AleDoc clinical-module migration is intentionally irreversible; "
        "preserve existing clinical data and apply a reviewed forward migration instead."
    )
