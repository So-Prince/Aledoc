
"""enforce encounter hospital patient link consistency

Revision ID: c1a89c87124c
Revises: 3685e3ace0a1
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c1a89c87124c"
down_revision: Union[str, Sequence[str], None] = "3685e3ace0a1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # First, make the referenced column pair unique.
    op.create_unique_constraint(
        "uq_patient_hospital_link_id_hospital",
        "patient_hospital_links",
        ["id", "hospital_id"],
    )

    # Remove the previous single-column foreign key.
    op.drop_constraint(
        "patient_encounters_patient_hospital_link_id_fkey",
        "patient_encounters",
        type_="foreignkey",
    )

    # Enforce that the patient link and encounter belong
    # to the same hospital.
    op.create_foreign_key(
        "fk_patient_encounter_link_hospital",
        "patient_encounters",
        "patient_hospital_links",
        ["patient_hospital_link_id", "hospital_id"],
        ["id", "hospital_id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    # Restore the previous relationship if rolled back.
    op.drop_constraint(
        "fk_patient_encounter_link_hospital",
        "patient_encounters",
        type_="foreignkey",
    )

    op.drop_constraint(
        "uq_patient_hospital_link_id_hospital",
        "patient_hospital_links",
        type_="unique",
    )

    op.create_foreign_key(
        "patient_encounters_patient_hospital_link_id_fkey",
        "patient_encounters",
        "patient_hospital_links",
        ["patient_hospital_link_id"],
        ["id"],
        ondelete="CASCADE",
    )
