
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import and_, exists, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    ClinicalNote,
    Department,
    EncounterCareTeam,
    EncounterObservation,
    HospitalMembership,
    PatientEncounter,
    PatientHospitalLink,
    StaffDepartmentAssignment,
    User,
)
from app.permissions import require_hospital_membership, write_audit
from app.routers.auth import get_current_user
from app.schemas import (
    CareTeamAssignmentRequest,
    CareTeamAssignmentResponse,
    ClinicalNoteCreateRequest,
    ClinicalNoteResponse,
    EncounterCreateRequest,
    EncounterResponse,
    EncounterUpdateRequest,
    ObservationCreateRequest,
    ObservationResponse,
)
from app.security import utcnow


router = APIRouter(
    prefix="/api/hospitals/{hospital_id}/encounters",
    tags=["patient encounters"],
)


CLINICAL_ROLES = {
    "department_lead",
    "clinician",
    "nurse",
    "technician",
}

FULL_CLINICAL_ROLES = {
    "department_lead",
    "clinician",
}

NOTE_READ_TYPES = {
    "department_lead": {
        "clinical", "progress", "assessment", "nursing", "technical"
    },
    "clinician": {
        "clinical", "progress", "assessment", "nursing", "technical"
    },
    "nurse": {
        "clinical", "progress", "assessment", "nursing"
    },
    "technician": {"technical"},
}

NOTE_CREATE_TYPES = {
    "department_lead": {
        "clinical", "progress", "assessment", "nursing", "technical"
    },
    "clinician": {
        "clinical", "progress", "assessment", "nursing", "technical"
    },
    "nurse": {"nursing"},
    "technician": {"technical"},
}

OBSERVATION_ROLES = {
    "department_lead",
    "clinician",
    "nurse",
}


def normalize_datetime(value: datetime | None) -> datetime | None:
    """Store timestamps as naive UTC, matching the existing database models."""
    if value is None:
        return None

    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    return value


def get_department_assignment(
    db: Session,
    user: User,
    hospital_id: int,
    department_id: int,
) -> StaffDepartmentAssignment | None:
    """Return an active assignment only when the hospital membership is active."""

    membership = db.scalar(
        select(HospitalMembership).where(
            HospitalMembership.user_id == user.id,
            HospitalMembership.hospital_id == hospital_id,
            HospitalMembership.is_active.is_(True),
        )
    )

    if (
        membership is None
        or user.role != "hospital_staff"
        or not user.is_active
        or not user.email_verified
    ):
        return None

    department = db.scalar(
        select(Department).where(
            Department.id == department_id,
            Department.hospital_id == hospital_id,
            Department.is_active.is_(True),
        )
    )

    if department is None:
        return None

    return db.scalar(
        select(StaffDepartmentAssignment).where(
            StaffDepartmentAssignment.user_id == user.id,
            StaffDepartmentAssignment.department_id == department_id,
            StaffDepartmentAssignment.is_active.is_(True),
        )
    )


def get_encounter(
    db: Session,
    hospital_id: int,
    encounter_id: int,
) -> PatientEncounter:
    """Load an encounter without allowing cross-hospital lookup."""

    encounter = db.scalar(
        select(PatientEncounter).where(
            PatientEncounter.id == encounter_id,
            PatientEncounter.hospital_id == hospital_id,
        )
    )

    if encounter is None:
        raise HTTPException(
            status_code=404,
            detail="Encounter not found.",
        )

    return encounter


def get_encounter_patient(
    db: Session,
    encounter: PatientEncounter,
):
    link = db.get(
        PatientHospitalLink,
        encounter.patient_hospital_link_id,
    )

    if (
        link is None
        or link.status != "active"
        or link.hospital_id != encounter.hospital_id
    ):
        raise HTTPException(
            status_code=404,
            detail="Encounter patient link is unavailable.",
        )

    patient = db.get(User, link.patient_id)

    if (
        patient is None
        or patient.role != "patient"
        or not patient.is_active
        or not patient.email_verified
    ):
        raise HTTPException(
            status_code=404,
            detail="Encounter patient is unavailable.",
        )

    return link, patient


def is_active_care_team_member(
    db: Session,
    encounter: PatientEncounter,
    user: User,
) -> bool:
    assignment = get_department_assignment(
        db,
        user,
        encounter.hospital_id,
        encounter.department_id,
    )

    if assignment is None or assignment.role not in CLINICAL_ROLES:
        return False

    care_team = db.scalar(
        select(EncounterCareTeam).where(
            EncounterCareTeam.encounter_id == encounter.id,
            EncounterCareTeam.user_id == user.id,
            EncounterCareTeam.is_active.is_(True),
        )
    )

    return care_team is not None


def require_encounter_creator_or_care_team(
    db: Session,
    encounter: PatientEncounter,
    user: User,
) -> str:
    """
    Administrative creators may see their own encounter's administrative
    information. Clinical users must be active care-team members.
    """

    assignment = get_department_assignment(
        db,
        user,
        encounter.hospital_id,
        encounter.department_id,
    )

    if assignment is None:
        raise HTTPException(
            status_code=404,
            detail="Encounter not found.",
        )

    if (
        assignment.role == "administrative_staff"
        and encounter.created_by_user_id == user.id
    ):
        return "administrative_staff"

    if (
        assignment.role in CLINICAL_ROLES
        and is_active_care_team_member(db, encounter, user)
    ):
        return assignment.role

    raise HTTPException(
        status_code=404,
        detail="Encounter not found.",
    )


def require_clinical_access(
    db: Session,
    encounter: PatientEncounter,
    user: User,
) -> str:
    role = require_encounter_creator_or_care_team(
        db,
        encounter,
        user,
    )

    if role not in CLINICAL_ROLES:
        raise HTTPException(
            status_code=403,
            detail="Clinical access is not permitted.",
        )

    return role


def build_encounter_response(
    db: Session,
    encounter: PatientEncounter,
) -> EncounterResponse:
    link, patient = get_encounter_patient(db, encounter)

    department = db.get(Department, encounter.department_id)

    if department is None:
        raise HTTPException(
            status_code=404,
            detail="Encounter department is unavailable.",
        )

    return EncounterResponse(
        id=encounter.id,
        patient_uid=patient.patient_uid,
        patient_name=patient.name,
        department_id=department.id,
        department_name=department.name,
        hospital_id=encounter.hospital_id,
        created_by_user_id=encounter.created_by_user_id,
        encounter_type=encounter.encounter_type,
        status=encounter.status,
        scheduled_at=encounter.scheduled_at,
        started_at=encounter.started_at,
        completed_at=encounter.completed_at,
        administrative_note=encounter.administrative_note,
        created_at=encounter.created_at,
        updated_at=encounter.updated_at,
    )


def audit_encounter_access(
    db: Session,
    user: User,
    hospital_id: int,
    encounter_id: int,
    action: str,
) -> None:
    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=hospital_id,
        action=action,
        resource_type="patient_encounter",
        resource_id=encounter_id,
    )


@router.post(
    "",
    response_model=EncounterResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_encounter(
    hospital_id: int,
    payload: EncounterCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_membership(db, user, hospital_id)

    assignment = get_department_assignment(
        db,
        user,
        hospital_id,
        payload.department_id,
    )

    if assignment is None or assignment.role not in {
        "department_lead",
        "clinician",
        "administrative_staff",
    }:
        raise HTTPException(
            status_code=403,
            detail="You are not permitted to register encounters in this department.",
        )

    patient = db.scalar(
        select(User).where(
            User.patient_uid == payload.patient_uid.strip().upper(),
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

    patient_link = db.scalar(
        select(PatientHospitalLink).where(
            PatientHospitalLink.patient_id == patient.id,
            PatientHospitalLink.hospital_id == hospital_id,
            PatientHospitalLink.status == "active",
        )
    )

    if patient_link is None:
        raise HTTPException(
            status_code=404,
            detail="Patient is not linked to this hospital.",
        )

    department = db.get(Department, payload.department_id)

    if (
        department is None
        or department.hospital_id != hospital_id
        or not department.is_active
    ):
        raise HTTPException(
            status_code=404,
            detail="Active department not found.",
        )

    encounter = PatientEncounter(
        patient_hospital_link_id=patient_link.id,
        hospital_id=hospital_id,
        department_id=department.id,
        created_by_user_id=user.id,
        encounter_type=payload.encounter_type.strip(),
        status="scheduled",
        scheduled_at=normalize_datetime(payload.scheduled_at),
        administrative_note=payload.administrative_note.strip(),
    )

    db.add(encounter)
    db.flush()

    # Automatically grant the clinical creator access to
    # the encounter they registered.
    if assignment.role in CLINICAL_ROLES:
        db.add(
            EncounterCareTeam(
                encounter_id=encounter.id,
                user_id=user.id,
                assigned_by_user_id=user.id,
                responsibility="encounter_creator",
                is_active=True,
            )
        )
        db.flush()

    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=hospital_id,
        action="encounter.create",
        resource_type="patient_encounter",
        resource_id=encounter.id,
    )

    db.commit()
    db.refresh(encounter)

    return build_encounter_response(db, encounter)


@router.get(
    "",
    response_model=list[EncounterResponse],
)
def list_encounters(
    hospital_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_membership(db, user, hospital_id)

    active_care_team = exists(
        select(EncounterCareTeam.id).where(
            EncounterCareTeam.encounter_id == PatientEncounter.id,
            EncounterCareTeam.user_id == user.id,
            EncounterCareTeam.is_active.is_(True),
        )
    )

    encounters = db.scalars(
        select(PatientEncounter)
        .join(
            Department,
            Department.id == PatientEncounter.department_id,
        )
        .join(
            StaffDepartmentAssignment,
            StaffDepartmentAssignment.department_id
            == PatientEncounter.department_id,
        )
        .where(
            PatientEncounter.hospital_id == hospital_id,
            Department.hospital_id == hospital_id,
            Department.is_active.is_(True),
            StaffDepartmentAssignment.user_id == user.id,
            StaffDepartmentAssignment.is_active.is_(True),
            or_(
                and_(
                    StaffDepartmentAssignment.role
                    == "administrative_staff",
                    PatientEncounter.created_by_user_id == user.id,
                ),
                and_(
                    StaffDepartmentAssignment.role.in_(
                        CLINICAL_ROLES
                    ),
                    active_care_team,
                ),
            ),
        )
        .order_by(PatientEncounter.created_at.desc())
    ).all()

    results = [
        build_encounter_response(db, encounter)
        for encounter in encounters
    ]

    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=hospital_id,
        action="encounter.list",
        resource_type="patient_encounter_collection",
        resource_id=hospital_id,
    )

    db.commit()

    return results


@router.get(
    "/{encounter_id}",
    response_model=EncounterResponse,
)
def read_encounter(
    hospital_id: int,
    encounter_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_membership(db, user, hospital_id)

    encounter = get_encounter(
        db,
        hospital_id,
        encounter_id,
    )

    require_encounter_creator_or_care_team(
        db,
        encounter,
        user,
    )

    audit_encounter_access(
        db,
        user,
        hospital_id,
        encounter.id,
        "encounter.view",
    )

    db.commit()

    return build_encounter_response(db, encounter)


@router.patch(
    "/{encounter_id}",
    response_model=EncounterResponse,
)
def update_encounter(
    hospital_id: int,
    encounter_id: int,
    payload: EncounterUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_membership(db, user, hospital_id)

    encounter = get_encounter(
        db,
        hospital_id,
        encounter_id,
    )

    role = require_encounter_creator_or_care_team(
        db,
        encounter,
        user,
    )

    changes = payload.model_dump(exclude_unset=True)

    if not changes:
        raise HTTPException(
            status_code=400,
            detail="No changes supplied.",
        )

    if "administrative_note" in changes:
        if (
            role != "administrative_staff"
            or encounter.created_by_user_id != user.id
        ):
            raise HTTPException(
                status_code=403,
                detail=(
                    "Only the administrative staff member who "
                    "registered this encounter can edit its "
                    "administrative note."
                ),
            )

        if changes["administrative_note"] is None:
            raise HTTPException(
                status_code=422,
                detail="Administrative note cannot be null.",
            )

        encounter.administrative_note = changes[
            "administrative_note"
        ].strip()

    if "status" in changes:
        new_status = changes["status"]

        if new_status is None:
            raise HTTPException(
                status_code=422,
                detail="Encounter status cannot be null.",
            )

        if role == "administrative_staff":
            if (
                encounter.status != "scheduled"
                or new_status != "cancelled"
            ):
                raise HTTPException(
                    status_code=403,
                    detail="Administrative staff may only cancel a scheduled encounter.",
                )

        elif role in FULL_CLINICAL_ROLES:
            if encounter.status in {"completed", "cancelled"}:
                raise HTTPException(
                    status_code=409,
                    detail="This encounter can no longer change status.",
                )

            if new_status == "in_progress":
                if encounter.status != "scheduled":
                    raise HTTPException(
                        status_code=409,
                        detail="Only scheduled encounters can be started.",
                    )
                encounter.started_at = utcnow()

            elif new_status == "completed":
                if encounter.status != "in_progress":
                    raise HTTPException(
                        status_code=409,
                        detail="Only in-progress encounters can be completed.",
                    )
                encounter.completed_at = utcnow()

            elif new_status == "cancelled":
                if encounter.status not in {"scheduled", "in_progress"}:
                    raise HTTPException(
                        status_code=409,
                        detail="Encounter cannot be cancelled in its current state.",
                    )

            elif new_status == "scheduled":
                raise HTTPException(
                    status_code=409,
                    detail="Encounter cannot be moved back to scheduled.",
                )

        else:
            raise HTTPException(
                status_code=403,
                detail="You are not permitted to change encounter status.",
            )

        encounter.status = new_status

    if "attending_clinician_email" in changes:
        if role != "department_lead":
            raise HTTPException(
                status_code=403,
                detail="Only the department lead can change the attending clinician.",
            )

        if encounter.status in {"completed", "cancelled"}:
            raise HTTPException(
                status_code=409,
                detail="The attending clinician cannot be changed for a closed encounter.",
            )

        email = changes["attending_clinician_email"]

        if email is None:
            encounter.attending_clinician_user_id = None
        else:
            target = db.scalar(
                select(User).where(
                    User.email == str(email).lower(),
                    User.role == "hospital_staff",
                    User.is_active.is_(True),
                    User.email_verified.is_(True),
                )
            )

            if target is None:
                raise HTTPException(
                    status_code=404,
                    detail="Eligible clinician not found.",
                )

            target_assignment = get_department_assignment(
                db,
                target,
                hospital_id,
                encounter.department_id,
            )

            if (
                target_assignment is None
                or target_assignment.role not in FULL_CLINICAL_ROLES
            ):
                raise HTTPException(
                    status_code=403,
                    detail="The selected staff member is not an eligible clinician in this department.",
                )

            if not is_active_care_team_member(
                db,
                encounter,
                target,
            ):
                raise HTTPException(
                    status_code=403,
                    detail="The selected clinician must first be assigned to the encounter care team.",
                )

            encounter.attending_clinician_user_id = target.id

    encounter.updated_at = utcnow()

    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=hospital_id,
        action="encounter.update",
        resource_type="patient_encounter",
        resource_id=encounter.id,
    )

    db.commit()
    db.refresh(encounter)

    return build_encounter_response(db, encounter)


@router.post(
    "/{encounter_id}/care-team",
    response_model=CareTeamAssignmentResponse,
    status_code=status.HTTP_201_CREATED,
)
def assign_care_team_member(
    hospital_id: int,
    encounter_id: int,
    payload: CareTeamAssignmentRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_membership(db, user, hospital_id)

    encounter = get_encounter(
        db,
        hospital_id,
        encounter_id,
    )

    caller_assignment = get_department_assignment(
        db,
        user,
        hospital_id,
        encounter.department_id,
    )

    if (
        caller_assignment is None
        or caller_assignment.role != "department_lead"
    ):
        raise HTTPException(
            status_code=403,
            detail="Only the department lead can manage the encounter care team.",
        )

    if encounter.status in {"completed", "cancelled"}:
        raise HTTPException(
            status_code=409,
            detail="Care-team assignments cannot be changed for a closed encounter.",
        )

    target = db.scalar(
        select(User).where(
            User.email == str(payload.email).lower(),
            User.role == "hospital_staff",
            User.is_active.is_(True),
            User.email_verified.is_(True),
        )
    )

    if target is None:
        raise HTTPException(
            status_code=404,
            detail="Eligible staff member not found.",
        )

    target_assignment = get_department_assignment(
        db,
        target,
        hospital_id,
        encounter.department_id,
    )

    if (
        target_assignment is None
        or target_assignment.role not in CLINICAL_ROLES
    ):
        raise HTTPException(
            status_code=403,
            detail="Staff member must have an active clinical assignment in this department.",
        )

    existing = db.scalar(
        select(EncounterCareTeam).where(
            EncounterCareTeam.encounter_id == encounter.id,
            EncounterCareTeam.user_id == target.id,
        )
    )

    if existing and existing.is_active:
        raise HTTPException(
            status_code=409,
            detail="Staff member is already assigned to this encounter.",
        )

    try:
        if existing:
            existing.is_active = True
            existing.revoked_at = None
            existing.assigned_at = utcnow()
            existing.assigned_by_user_id = user.id
            existing.responsibility = payload.responsibility.strip()
            assignment = existing
        else:
            assignment = EncounterCareTeam(
                encounter_id=encounter.id,
                user_id=target.id,
                assigned_by_user_id=user.id,
                responsibility=payload.responsibility.strip(),
                is_active=True,
            )
            db.add(assignment)

        db.flush()

        write_audit(
            db,
            actor_user_id=user.id,
            hospital_id=hospital_id,
            action="encounter.care_team.assign",
            resource_type="encounter_care_team",
            resource_id=assignment.id,
        )

        db.commit()
        db.refresh(assignment)

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Care-team assignment conflicts with an existing record.",
        )

    return CareTeamAssignmentResponse(
        id=assignment.id,
        encounter_id=encounter.id,
        user_id=target.id,
        staff_name=target.name,
        staff_email=target.email,
        responsibility=assignment.responsibility,
        is_active=assignment.is_active,
        assigned_at=assignment.assigned_at,
    )


@router.delete(
    "/{encounter_id}/care-team/{staff_id}",
)
def revoke_care_team_member(
    hospital_id: int,
    encounter_id: int,
    staff_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_membership(db, user, hospital_id)

    encounter = get_encounter(
        db,
        hospital_id,
        encounter_id,
    )

    caller_assignment = get_department_assignment(
        db,
        user,
        hospital_id,
        encounter.department_id,
    )

    if (
        caller_assignment is None
        or caller_assignment.role != "department_lead"
    ):
        raise HTTPException(
            status_code=403,
            detail="Only the department lead can manage the encounter care team.",
        )

    assignment = db.scalar(
        select(EncounterCareTeam).where(
            EncounterCareTeam.encounter_id == encounter.id,
            EncounterCareTeam.user_id == staff_id,
            EncounterCareTeam.is_active.is_(True),
        )
    )

    if assignment is None:
        raise HTTPException(
            status_code=404,
            detail="Active care-team assignment not found.",
        )

    assignment.is_active = False
    assignment.revoked_at = utcnow()

    if encounter.attending_clinician_user_id == staff_id:
        encounter.attending_clinician_user_id = None

    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=hospital_id,
        action="encounter.care_team.revoke",
        resource_type="encounter_care_team",
        resource_id=assignment.id,
    )

    db.commit()

    return {
        "message": "Care-team access revoked.",
        "staff_id": staff_id,
    }


@router.post(
    "/{encounter_id}/notes",
    response_model=ClinicalNoteResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_clinical_note(
    hospital_id: int,
    encounter_id: int,
    payload: ClinicalNoteCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_membership(db, user, hospital_id)

    encounter = get_encounter(
        db,
        hospital_id,
        encounter_id,
    )

    role = require_clinical_access(db, encounter, user)

    if payload.note_type not in NOTE_CREATE_TYPES.get(role, set()):
        raise HTTPException(
            status_code=403,
            detail="Your department role cannot create this note type.",
        )

    if encounter.status in {"completed", "cancelled"}:
        raise HTTPException(
            status_code=409,
            detail="Clinical notes cannot be added to a closed encounter.",
        )

    note = ClinicalNote(
        encounter_id=encounter.id,
        author_user_id=user.id,
        note_type=payload.note_type,
        content=payload.content,
    )

    db.add(note)
    db.flush()

    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=hospital_id,
        action="clinical_note.create",
        resource_type="clinical_note",
        resource_id=note.id,
    )

    db.commit()
    db.refresh(note)

    return ClinicalNoteResponse(
        id=note.id,
        encounter_id=encounter.id,
        author_user_id=user.id,
        author_name=user.name,
        note_type=note.note_type,
        content=note.content,
        created_at=note.created_at,
    )


@router.get(
    "/{encounter_id}/notes",
    response_model=list[ClinicalNoteResponse],
)
def list_clinical_notes(
    hospital_id: int,
    encounter_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_membership(db, user, hospital_id)

    encounter = get_encounter(
        db,
        hospital_id,
        encounter_id,
    )

    role = require_clinical_access(db, encounter, user)
    permitted_types = NOTE_READ_TYPES.get(role, set())

    rows = db.execute(
    select(ClinicalNote, User)
    .join(User, User.id == ClinicalNote.author_user_id)
    .where(
        ClinicalNote.encounter_id == encounter.id,
        ClinicalNote.note_type.in_(permitted_types),
    )
    .order_by(ClinicalNote.created_at.asc())
).all()

    results = []

    for note, author in rows:
        # if note.note_type not in permitted_types:
        #     continue

        results.append(
            ClinicalNoteResponse(
                id=note.id,
                encounter_id=note.encounter_id,
                author_user_id=author.id,
                author_name=author.name,
                note_type=note.note_type,
                content=note.content,
                created_at=note.created_at,
            )
        )

    audit_encounter_access(
        db,
        user,
        hospital_id,
        encounter.id,
        "clinical_note.list",
    )

    db.commit()

    return results


@router.post(
    "/{encounter_id}/observations",
    response_model=ObservationResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_observation(
    hospital_id: int,
    encounter_id: int,
    payload: ObservationCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_membership(db, user, hospital_id)

    encounter = get_encounter(
        db,
        hospital_id,
        encounter_id,
    )

    role = require_clinical_access(db, encounter, user)

    if role not in OBSERVATION_ROLES:
        raise HTTPException(
            status_code=403,
            detail="Your department role cannot record observations.",
        )

    if encounter.status in {"completed", "cancelled"}:
        raise HTTPException(
            status_code=409,
            detail="Observations cannot be added to a closed encounter.",
        )

    observation = EncounterObservation(
        encounter_id=encounter.id,
        recorded_by_user_id=user.id,
        observation_type=payload.observation_type,
        value=payload.value,
        unit=payload.unit.strip(),
        measured_at=normalize_datetime(payload.measured_at) or utcnow(),
    )

    db.add(observation)
    db.flush()

    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=hospital_id,
        action="encounter_observation.create",
        resource_type="encounter_observation",
        resource_id=observation.id,
    )

    db.commit()
    db.refresh(observation)

    return ObservationResponse(
        id=observation.id,
        encounter_id=encounter.id,
        recorded_by_user_id=user.id,
        recorder_name=user.name,
        observation_type=observation.observation_type,
        value=observation.value,
        unit=observation.unit,
        measured_at=observation.measured_at,
        created_at=observation.created_at,
    )


@router.get(
    "/{encounter_id}/observations",
    response_model=list[ObservationResponse],
)
def list_observations(
    hospital_id: int,
    encounter_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_membership(db, user, hospital_id)

    encounter = get_encounter(
        db,
        hospital_id,
        encounter_id,
    )

    role = require_clinical_access(db, encounter, user)

    if role not in OBSERVATION_ROLES:
        raise HTTPException(
            status_code=403,
            detail="Your department role cannot view observations.",
        )

    rows = db.execute(
        select(EncounterObservation, User)
        .join(
            User,
            User.id == EncounterObservation.recorded_by_user_id,
        )
        .where(
            EncounterObservation.encounter_id == encounter.id,
        )
        .order_by(EncounterObservation.measured_at.asc())
    ).all()

    results = [
        ObservationResponse(
            id=observation.id,
            encounter_id=observation.encounter_id,
            recorded_by_user_id=recorder.id,
            recorder_name=recorder.name,
            observation_type=observation.observation_type,
            value=observation.value,
            unit=observation.unit,
            measured_at=observation.measured_at,
            created_at=observation.created_at,
        )
        for observation, recorder in rows
    ]

    audit_encounter_access(
        db,
        user,
        hospital_id,
        encounter.id,
        "encounter_observation.list",
    )

    db.commit()

    return results
