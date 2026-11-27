from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    Hospital,
    Notification,
    PatientHospitalLink,
    Referral,
    User,
    utcnow,
)
from app.permissions import (
    require_hospital_permission,
    write_audit,
    notify_hospital_members,
)
from app.routers.auth import get_current_user
from app.schemas import (
    ReferralConsentRequest,
    ReferralCreateRequest,
    ReferralResponseRequest,
    ReferralView,
)


router = APIRouter(prefix="/api/referrals", tags=["referrals"])


def _view(referral: Referral, patient: User) -> ReferralView:
    return ReferralView(
        id=referral.id,
        patient_uid=patient.patient_uid,
        patient_name=patient.name,
        from_hospital_id=referral.from_hospital_id,
        to_hospital_id=referral.to_hospital_id,
        reason=referral.reason,
        status=referral.status,
        patient_consent_at=(
            referral.patient_consent_at.isoformat() + "Z"
            if referral.patient_consent_at
            else None
        ),
        response_note=referral.response_note,
        created_at=referral.created_at.isoformat() + "Z",
    )


def _get_patient(db: Session, referral: Referral) -> User:
    patient = db.scalar(
        select(User).where(
            User.id == referral.patient_id,
            User.role == "patient",
            User.is_active.is_(True),
            User.email_verified.is_(True),
        )
    )

    if patient is None:
        raise HTTPException(
            status_code=404,
            detail="Referral not found.",
        )

    return patient


@router.post(
    "",
    response_model=ReferralView,
    status_code=status.HTTP_201_CREATED,
)
def create_referral(
    payload: ReferralCreateRequest,
    from_hospital_id: int = Query(gt=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_permission(
        db, user, from_hospital_id, "create_referrals"
    )

    if payload.to_hospital_id == from_hospital_id:
        raise HTTPException(
            status_code=400,
            detail="A referral must target a different hospital.",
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
            detail="Patient not found.",
        )

    source_link = db.scalar(
        select(PatientHospitalLink).where(
            PatientHospitalLink.patient_id == patient.id,
            PatientHospitalLink.hospital_id == from_hospital_id,
            PatientHospitalLink.status == "active",
        )
    )

    if source_link is None:
        raise HTTPException(
            status_code=404,
            detail="Patient is not linked to the referring hospital.",
        )

    destination = db.scalar(
        select(Hospital).where(
            Hospital.id == payload.to_hospital_id,
            Hospital.is_active.is_(True),
        )
    )

    if destination is None:
        raise HTTPException(
            status_code=404,
            detail="Destination hospital not found.",
        )

    referral = Referral(
        patient_id=patient.id,
        from_hospital_id=from_hospital_id,
        to_hospital_id=payload.to_hospital_id,
        created_by_user_id=user.id,
        reason=payload.reason.strip(),
        status="awaiting_consent",
    )

    db.add(referral)
    db.flush()

    db.add(
        Notification(
            recipient_user_id=patient.id,
            hospital_id=from_hospital_id,
            event_type="referral.consent_requested",
            title="Referral consent requested",
            message=(
                "Your hospital has requested your consent "
                "for a referral."
            ),
            resource_type="referral",
            resource_id=referral.id,
        )
    )

    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=from_hospital_id,
        action="referral.create",
        resource_type="referral",
        resource_id=referral.id,
    )

    db.commit()
    db.refresh(referral)

    return _view(referral, patient)


@router.get("/outgoing", response_model=list[ReferralView])
def outgoing_referrals(
    hospital_id: int = Query(gt=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_permission(
        db, user, hospital_id, "view_referrals"
    )

    rows = db.execute(
        select(Referral, User)
        .join(User, User.id == Referral.patient_id)
        .where(
            Referral.from_hospital_id == hospital_id,
            User.role == "patient",
            User.is_active.is_(True),
            User.email_verified.is_(True),
        )
        .order_by(Referral.created_at.desc())
    ).all()

    return [
        _view(referral, patient)
        for referral, patient in rows
    ]


@router.get("/incoming", response_model=list[ReferralView])
def incoming_referrals(
    hospital_id: int = Query(gt=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_permission(
        db, user, hospital_id, "view_referrals"
    )

    rows = db.execute(
        select(Referral, User)
        .join(User, User.id == Referral.patient_id)
        .where(
            Referral.to_hospital_id == hospital_id,
            Referral.status.in_(
                ["pending", "accepted", "declined"]
            ),
            Referral.patient_consent_at.is_not(None),
            User.role == "patient",
            User.is_active.is_(True),
            User.email_verified.is_(True),
        )
        .order_by(Referral.created_at.desc())
    ).all()

    return [
        _view(referral, patient)
        for referral, patient in rows
    ]


@router.get("/mine", response_model=list[ReferralView])
def patient_referrals(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "patient":
        raise HTTPException(
            status_code=403,
            detail="Patient account required.",
        )

    rows = db.execute(
        select(Referral, User)
        .join(User, User.id == Referral.patient_id)
        .where(
            Referral.patient_id == user.id,
            User.role == "patient",
            User.is_active.is_(True),
            User.email_verified.is_(True),
        )
        .order_by(Referral.created_at.desc())
    ).all()

    return [
        _view(referral, patient)
        for referral, patient in rows
    ]


@router.post("/{referral_id}/consent")
def give_referral_consent(
    referral_id: int,
    payload: ReferralConsentRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "patient":
        raise HTTPException(
            status_code=404,
            detail="Referral not found.",
        )

    referral = db.get(Referral, referral_id)

    if referral is None or referral.patient_id != user.id:
        raise HTTPException(
            status_code=404,
            detail="Referral not found.",
        )

    now = utcnow()

    if payload.consent:
        new_status = "pending"
        consent_time = now
    else:
        new_status = "declined_by_patient"
        consent_time = None

    result = db.execute(
        update(Referral)
        .where(
            Referral.id == referral_id,
            Referral.patient_id == user.id,
            Referral.status == "awaiting_consent",
            Referral.patient_consent_at.is_(None),
        )
        .values(
            status=new_status,
            patient_consent_at=consent_time,
        )
        .execution_options(synchronize_session=False)
    )

    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="This referral is no longer awaiting consent.",
        )

    if payload.consent:
        notify_hospital_members(
            db,
            hospital_id=referral.to_hospital_id,
            event_type="referral.received",
            title="New incoming referral",
            message=(
                "A patient has consented to a referral "
                "to your hospital."
            ),
            resource_type="referral",
            resource_id=referral.id,
        )

    notify_hospital_members(
        db,
        hospital_id=referral.from_hospital_id,
        event_type="referral.consent_updated",
        title="Referral consent updated",
        message=(
            "The patient has responded to the "
            "referral consent request."
        ),
        resource_type="referral",
        resource_id=referral.id,
    )

    outcome = "consented" if payload.consent else "declined"

    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=referral.from_hospital_id,
        action=f"referral.patient_{outcome}",
        resource_type="referral",
        resource_id=referral.id,
    )

    db.commit()

    return {
        "message": "Your referral consent response has been recorded.",
        "status": new_status,
    }


@router.post("/{referral_id}/respond")
def respond_to_referral(
    referral_id: int,
    payload: ReferralResponseRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    referral = db.get(Referral, referral_id)

    if referral is None:
        raise HTTPException(
            status_code=404,
            detail="Referral not found.",
        )

    require_hospital_permission(
        db,
        user,
        referral.to_hospital_id,
        "respond_referrals",
    )

    result = db.execute(
        update(Referral)
        .where(
            Referral.id == referral_id,
            Referral.to_hospital_id == referral.to_hospital_id,
            Referral.status == "pending",
            Referral.patient_consent_at.is_not(None),
        )
        .values(
            status=payload.decision,
            response_note=payload.response_note.strip(),
        )
        .execution_options(synchronize_session=False)
    )

    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=(
                "Referral is no longer available "
                "for a hospital response."
            ),
        )

    if payload.decision == "accepted":
        link = db.scalar(
            select(PatientHospitalLink).where(
                PatientHospitalLink.patient_id == referral.patient_id,
                PatientHospitalLink.hospital_id == referral.to_hospital_id,
            )
        )

        if link is None:
            db.add(
                PatientHospitalLink(
                    patient_id=referral.patient_id,
                    hospital_id=referral.to_hospital_id,
                    status="active",
                )
            )
        else:
            link.status = "active"

    db.add(
        Notification(
            recipient_user_id=referral.patient_id,
            hospital_id=referral.to_hospital_id,
            event_type="referral.response",
            title="Referral response received",
            message=(
                "The receiving hospital has responded "
                "to your referral."
            ),
            resource_type="referral",
            resource_id=referral.id,
        )
    )

    notify_hospital_members(
        db,
        hospital_id=referral.from_hospital_id,
        event_type="referral.response",
        title="Referral response received",
        message=(
            "The receiving hospital has responded "
            "to an outgoing referral."
        ),
        resource_type="referral",
        resource_id=referral.id,
    )

    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=referral.to_hospital_id,
        action=f"referral.{payload.decision}",
        resource_type="referral",
        resource_id=referral.id,
    )

    db.commit()

    return {
        "message": "Referral response recorded.",
        "status": payload.decision,
    }


@router.get("/{referral_id}", response_model=ReferralView)
def get_referral(
    referral_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    referral = db.get(Referral, referral_id)

    if referral is None:
        raise HTTPException(
            status_code=404,
            detail="Referral not found.",
        )

    if user.role == "patient" and user.id == referral.patient_id:
        return _view(referral, _get_patient(db, referral))

    if user.role != "hospital_staff":
        raise HTTPException(
            status_code=404,
            detail="Referral not found.",
        )

    # The source hospital can view its own referral at every stage.
    try:
        require_hospital_permission(
            db,
            user,
            referral.from_hospital_id,
            "view_referrals",
        )
        return _view(referral, _get_patient(db, referral))
    except HTTPException as exc:
        if exc.status_code not in (403, 404):
            raise

    # The destination hospital can only view referrals after consent.
    if (
        referral.patient_consent_at is None
        or referral.status not in {"pending", "accepted", "declined"}
    ):
        raise HTTPException(
            status_code=404,
            detail="Referral not found.",
        )

    try:
        require_hospital_permission(
            db,
            user,
            referral.to_hospital_id,
            "view_referrals",
        )
    except HTTPException as exc:
        if exc.status_code in (403, 404):
            raise HTTPException(
                status_code=404,
                detail="Referral not found.",
            ) from exc
        raise

    return _view(referral, _get_patient(db, referral))