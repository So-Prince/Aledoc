from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    Hospital,
    HospitalMembership,
    PatientHospitalLink,
    User,
)
from app.permissions import (
    require_hospital_permission,
    write_audit,
)
from app.routers.auth import get_current_user
from app.schemas import (
    AddMemberRequest,
    HospitalSummary,
    LinkPatientRequest,
    PatientLinkResponse,
)


router = APIRouter(prefix="/api/hospitals", tags=["hospitals"])


@router.get("/mine", response_model=list[HospitalSummary])
def my_hospitals(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if (
        user.role != "hospital_staff"
        or not user.is_active
        or not user.email_verified
    ):
        return []

    rows = db.execute(
        select(Hospital, HospitalMembership.role)
        .join(
            HospitalMembership,
            HospitalMembership.hospital_id == Hospital.id,
        )
        .where(
            HospitalMembership.user_id == user.id,
            HospitalMembership.is_active.is_(True),
            HospitalMembership.role.in_(
                ["hospital_admin", "doctor", "referral_coordinator", "staff"]
            ),
            Hospital.is_active.is_(True),
        )
        .order_by(Hospital.name)
    ).all()

    return [
        HospitalSummary(
            id=hospital.id,
            name=hospital.name,
            area=hospital.area,
            membership_role=role,
        )
        for hospital, role in rows
    ]


@router.post(
    "/{hospital_id}/members",
    status_code=status.HTTP_201_CREATED,
)
def add_hospital_member(
    hospital_id: int,
    payload: AddMemberRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_permission(
        db, user, hospital_id, "manage_members"
    )

    email = str(payload.email).strip().lower()

    target = db.scalar(
        select(User).where(
            User.email == email,
            User.is_active.is_(True),
            User.email_verified.is_(True),
            User.role == "hospital_staff",
        )
    )

    if target is None:
        raise HTTPException(
            status_code=404,
            detail="Verified hospital staff account not found.",
        )

    if target.id == user.id:
        raise HTTPException(
            status_code=400,
            detail="You cannot change your own hospital membership.",
        )

    membership = db.scalar(
        select(HospitalMembership).where(
            HospitalMembership.user_id == target.id,
            HospitalMembership.hospital_id == hospital_id,
        )
    )

    if membership is None:
        membership = HospitalMembership(
            user_id=target.id,
            hospital_id=hospital_id,
            role=payload.role,
            is_active=True,
        )
        db.add(membership)
    else:
        membership.role = payload.role
        membership.is_active = True

    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=hospital_id,
        action="hospital.member.upsert",
        resource_type="hospital_membership",
        resource_id=target.id,
    )

    db.commit()

    return {
        "message": "Hospital membership saved.",
        "user_id": target.id,
        "role": payload.role,
    }


@router.delete("/{hospital_id}/members/{member_user_id}")
def deactivate_hospital_member(
    hospital_id: int,
    member_user_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_permission(
        db, user, hospital_id, "manage_members"
    )

    membership = db.scalar(
        select(HospitalMembership).where(
            HospitalMembership.hospital_id == hospital_id,
            HospitalMembership.user_id == member_user_id,
            HospitalMembership.is_active.is_(True),
        )
    )

    if membership is None:
        raise HTTPException(
            status_code=404,
            detail="Active membership not found.",
        )

    if member_user_id == user.id:
        raise HTTPException(
            status_code=400,
            detail="You cannot deactivate your own administrator membership.",
        )

    membership.is_active = False

    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=hospital_id,
        action="hospital.member.deactivate",
        resource_type="hospital_membership",
        resource_id=member_user_id,
    )

    db.commit()

    return {"message": "Hospital membership deactivated."}


@router.post(
    "/{hospital_id}/patients",
    response_model=PatientLinkResponse,
    status_code=status.HTTP_201_CREATED,
)
def link_patient(
    hospital_id: int,
    payload: LinkPatientRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_permission(
        db, user, hospital_id, "link_patients"
    )

    patient_uid = payload.patient_uid.strip().upper()

    patient = db.scalar(
        select(User).where(
            User.patient_uid == patient_uid,
            User.role == "patient",
            User.is_active.is_(True),
            User.email_verified.is_(True),
        )
    )

    if patient is None:
        raise HTTPException(
            status_code=404,
            detail="Patient account not found.",
        )

    link = db.scalar(
        select(PatientHospitalLink).where(
            PatientHospitalLink.patient_id == patient.id,
            PatientHospitalLink.hospital_id == hospital_id,
        )
    )
    duplicate_mrn = None

    if payload.local_patient_id:
        duplicate_mrn = db.scalar(
            select(PatientHospitalLink).where(
                PatientHospitalLink.hospital_id == hospital_id,
                PatientHospitalLink.local_patient_id.is_not(None),
                func.lower(
                    func.trim(PatientHospitalLink.local_patient_id)
                ) == payload.local_patient_id.lower(),
                PatientHospitalLink.patient_id != patient.id,
            )
        )

    if duplicate_mrn is not None:
        raise HTTPException(
            status_code=409,
            detail="This Medical Record Number is already assigned in this hospital.",
        )
    creating_link = link is None

    if creating_link:
        link = PatientHospitalLink(
            patient_id=patient.id,
            hospital_id=hospital_id,
            local_patient_id=payload.local_patient_id,
            status="active",
        )
        db.add(link)
    else:
        link.status = "active"
        link.local_patient_id = payload.local_patient_id

    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=hospital_id,
        action="patient.link",
        resource_type="patient_hospital_link",
        resource_id=patient.id,
    )

    try:
        db.commit()
    except IntegrityError:
        db.rollback()

        # A concurrent request may have created this link after
        # our initial lookup. Return a controlled conflict instead
        # of exposing a database integrity error.
        if creating_link:
            existing_link = db.scalar(
                select(PatientHospitalLink).where(
                    PatientHospitalLink.patient_id == patient.id,
                    PatientHospitalLink.hospital_id == hospital_id,
                )
            )

            if existing_link is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Patient is already linked to this hospital.",
                )

        raise

    db.refresh(link)

    return PatientLinkResponse(
        id=link.id,
        patient_uid=patient.patient_uid,
        patient_name=patient.name,
        local_patient_id=link.local_patient_id,
        status=link.status,
    )


@router.get(
    "/{hospital_id}/patients",
    response_model=list[PatientLinkResponse],
)
def list_hospital_patients(
    hospital_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_permission(
        db, user, hospital_id, "view_patients"
    )

    rows = db.execute(
        select(PatientHospitalLink, User)
        .join(User, User.id == PatientHospitalLink.patient_id)
        .where(
            PatientHospitalLink.hospital_id == hospital_id,
            PatientHospitalLink.status == "active",
            User.role == "patient",
            User.is_active.is_(True),
            User.email_verified.is_(True),
        )
        .order_by(User.name)
    ).all()

    return [
        PatientLinkResponse(
            id=link.id,
            patient_uid=patient.patient_uid,
            patient_name=patient.name,
            local_patient_id=link.local_patient_id,
            status=link.status,
        )
        for link, patient in rows
    ]