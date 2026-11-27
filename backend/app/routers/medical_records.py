
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    Department,
    HospitalMembership,
    PatientEncounter,
    PatientHospitalLink,
    StaffDepartmentAssignment,
    User,
)
from app.permissions import (
    require_hospital_membership,
    write_audit,
)
from app.routers.auth import get_current_user
from app.schemas import (
    MedicalRecordEncounterSummary,
    MedicalRecordNumberUpdateRequest,
    MedicalRecordResponse,
    MedicalRecordSearchItem,
)


router = APIRouter(
    prefix="/api/hospitals/{hospital_id}/medical-records",
    tags=["medical-records"],
)


def require_medical_records_access(
    db: Session,
    user: User,
    hospital_id: int,
) -> HospitalMembership:
    """
    Hospital administrators have access to their hospital's
    administrative patient records.

    Other users must have the medical_records_officer role
    in an active department assignment in that hospital.
    """

    membership = require_hospital_membership(
        db,
        user,
        hospital_id,
    )

    if membership.role == "hospital_admin":
        return membership

    assignment = db.scalar(
        select(StaffDepartmentAssignment)
        .join(
            Department,
            Department.id == StaffDepartmentAssignment.department_id,
        )
        .where(
            StaffDepartmentAssignment.user_id == user.id,
            StaffDepartmentAssignment.role == "medical_records_officer",
            StaffDepartmentAssignment.is_active.is_(True),
            Department.hospital_id == hospital_id,
            Department.is_active.is_(True),
        )
    )

    if assignment is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Medical Records access is not permitted.",
        )

    return membership


def get_patient_link(
    db: Session,
    hospital_id: int,
    patient_link_id: int,
) -> tuple[PatientHospitalLink, User]:
    """
    Retrieve a patient link only within the requested hospital.
    Inactive links and unavailable patient accounts are not exposed.
    """

    row = db.execute(
        select(PatientHospitalLink, User)
        .join(
            User,
            User.id == PatientHospitalLink.patient_id,
        )
        .where(
            PatientHospitalLink.id == patient_link_id,
            PatientHospitalLink.hospital_id == hospital_id,
            PatientHospitalLink.status == "active",
            User.role == "patient",
            User.is_active.is_(True),
            User.email_verified.is_(True),
        )
    ).first()

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patient record not found.",
        )

    return row


def audit_medical_record_access(
    db: Session,
    user: User,
    hospital_id: int,
    patient_link_id: int,
    action: str,
) -> None:
    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=hospital_id,
        action=action,
        resource_type="patient_hospital_link",
        resource_id=patient_link_id,
    )


@router.get(
    "/patients/search",
    response_model=list[MedicalRecordSearchItem],
)
def search_medical_records(
    hospital_id: int,
    q: str = Query(min_length=2, max_length=100),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_medical_records_access(
        db,
        user,
        hospital_id,
    )

    search_term = q.strip()

    if len(search_term) < 2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Search term must contain at least two characters.",
        )

    pattern = f"%{search_term}%"

    rows = db.execute(
        select(PatientHospitalLink, User)
        .join(
            User,
            User.id == PatientHospitalLink.patient_id,
        )
        .where(
            PatientHospitalLink.hospital_id == hospital_id,
            PatientHospitalLink.status == "active",
            User.role == "patient",
            User.is_active.is_(True),
            User.email_verified.is_(True),
            or_(
                User.name.ilike(pattern),
                User.patient_uid.ilike(pattern),
                PatientHospitalLink.local_patient_id.ilike(pattern),
            ),
        )
        .order_by(User.name, PatientHospitalLink.id)
        .limit(limit)
        .offset(offset)
    ).all()

    # Record the search without storing the search text,
    # which could itself contain patient-identifying information.
    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=hospital_id,
        action="medical_record.search",
        resource_type="medical_record_search",
        resource_id=None,
    )

    db.commit()

    return [
        MedicalRecordSearchItem(
            patient_link_id=link.id,
            patient_uid=patient.patient_uid,
            patient_name=patient.name,
            local_patient_id=link.local_patient_id,
            link_status=link.status,
            linked_at=link.created_at,
        )
        for link, patient in rows
    ]


@router.get(
    "/patients/{patient_link_id}",
    response_model=MedicalRecordResponse,
)
def get_medical_record(
    hospital_id: int,
    patient_link_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_medical_records_access(
        db,
        user,
        hospital_id,
    )

    link, patient = get_patient_link(
        db,
        hospital_id,
        patient_link_id,
    )

    rows = db.execute(
        select(PatientEncounter, Department)
        .join(
            Department,
            Department.id == PatientEncounter.department_id,
        )
        .where(
            PatientEncounter.patient_hospital_link_id == link.id,
            PatientEncounter.hospital_id == hospital_id,
        )
        .order_by(
            PatientEncounter.created_at.desc(),
            PatientEncounter.id.desc(),
        )
    ).all()

    encounter_summaries = [
        MedicalRecordEncounterSummary(
            id=encounter.id,
            department_id=department.id,
            department_name=department.name,
            encounter_type=encounter.encounter_type,
            status=encounter.status,
            scheduled_at=encounter.scheduled_at,
            started_at=encounter.started_at,
            completed_at=encounter.completed_at,
            created_at=encounter.created_at,
        )
        for encounter, department in rows
    ]

    audit_medical_record_access(
        db,
        user,
        hospital_id,
        link.id,
        "medical_record.view",
    )

    db.commit()

    return MedicalRecordResponse(
        patient_link_id=link.id,
        hospital_id=hospital_id,
        patient_uid=patient.patient_uid,
        patient_name=patient.name,
        local_patient_id=link.local_patient_id,
        link_status=link.status,
        linked_at=link.created_at,
        encounters=encounter_summaries,
    )


@router.patch(
    "/patients/{patient_link_id}/mrn",
    response_model=MedicalRecordSearchItem,
)
def update_medical_record_number(
    hospital_id: int,
    patient_link_id: int,
    payload: MedicalRecordNumberUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_medical_records_access(
        db,
        user,
        hospital_id,
    )

    link, patient = get_patient_link(
        db,
        hospital_id,
        patient_link_id,
    )

    normalized_mrn = payload.local_patient_id

    existing = db.scalar(
        select(PatientHospitalLink).where(
            PatientHospitalLink.hospital_id == hospital_id,
            PatientHospitalLink.id != link.id,
            PatientHospitalLink.local_patient_id.is_not(None),
            func.lower(
                func.trim(PatientHospitalLink.local_patient_id)
            ) == normalized_mrn.lower(),
        )
    )

    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This Medical Record Number is already assigned in this hospital.",
        )

    link.local_patient_id = normalized_mrn

    try:
        db.flush()

        write_audit(
            db,
            actor_user_id=user.id,
            hospital_id=hospital_id,
            action="medical_record.mrn.update",
            resource_type="patient_hospital_link",
            resource_id=link.id,
        )

        db.commit()
        db.refresh(link)

    except IntegrityError:
        db.rollback()

        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This Medical Record Number is already assigned in this hospital.",
        )

    return MedicalRecordSearchItem(
        patient_link_id=link.id,
        patient_uid=patient.patient_uid,
        patient_name=patient.name,
        local_patient_id=link.local_patient_id,
        link_status=link.status,
        linked_at=link.created_at,
    )
