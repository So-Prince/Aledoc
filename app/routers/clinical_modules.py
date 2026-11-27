from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    ClinicalModuleEvent,
    ClinicalModuleRecord,
    Department,
    EncounterCareTeam,
    HospitalMembership,
    Notification,
    PatientEncounter,
    PatientHospitalLink,
    ServiceRequest,
    ServiceRequestRoute,
    ServiceRequestType,
    ServiceRequestTypePermission,
    StaffDepartmentAssignment,
    User,
)
from app.permissions import require_hospital_membership, write_audit
from app.routers.auth import get_current_user
from app.schemas import (
    ClinicalModuleCreateRequest,
    ClinicalModuleEventResponse,
    ClinicalModuleRecordResponse,
    ClinicalModuleTransitionRequest,
    ClinicalModuleUpdateRequest,
)
from app.security import utcnow


router = APIRouter(
    prefix="/api/hospitals/{hospital_id}/clinical-modules",
    tags=["department clinical modules"],
)

# These are application module identifiers, not fixed hospital department names.
MODULES: dict[str, dict[str, Any]] = {
    "doctors": {
        "roles": {"department_lead", "clinician"},
        "types": {
            "assessment": {"assessment"},
            "diagnosis": {"diagnosis"},
            "treatment_plan": {"plan"},
            "prescription": {"medication", "dose"},
            "laboratory_order": {"test_name"},
            "imaging_order": {"modality", "body_site"},
            "clinical_review": {"review"},
        },
        "optional_patient": set(),
    },
    "nursing": {
        "roles": {"department_lead", "nurse"},
        "types": {
            "assessment": {"assessment"},
            "care_plan": {"plan"},
            "observation": {"observation_type", "value"},
            "medication_administration": {"medication", "dose", "administered_at"},
            "intake_output": {"kind", "amount", "unit"},
            "handover": {"handover"},
        },
        "optional_patient": set(),
    },
    "laboratory": {
        "roles": {"department_lead", "technician", "laboratory_technician"},
        "types": {
            "test_catalogue": {"test_code", "test_name"},
            "test_order": {"test_code"},
            "specimen": {"specimen_type", "collected_at"},
            "result": {"test_name", "result"},
            "verification": {"result_record_id", "decision"},
            "critical_result": {"result_record_id", "notification_note"},
        },
        "optional_patient": {"test_catalogue"},
    },
    "pharmacy": {
        "roles": {"department_lead", "pharmacist"},
        "types": {
            "medication_catalogue": {"medication_name", "strength", "form"},
            "prescription_review": {"prescription_record_id", "decision"},
            "dispense": {"prescription_record_id", "medication", "quantity"},
            "refill": {"dispense_record_id", "quantity"},
            "stock_movement": {"medication", "quantity", "movement_type"},
            "batch": {"medication", "batch_number", "expiry_date", "quantity"},
        },
        "optional_patient": {
            "medication_catalogue", "stock_movement", "batch"
        },
    },
    "radiology": {
        "roles": {"department_lead", "technician", "radiologist"},
        "types": {
            "imaging_order": {"modality", "body_site"},
            "schedule": {"scheduled_at"},
            "examination": {"performed_at"},
            "report": {"findings", "impression"},
            "verification": {"report_record_id", "decision"},
        },
        "optional_patient": set(),
    },
    "blood_bank": {
        "roles": {"department_lead", "technician", "blood_bank_technician"},
        "types": {
            "blood_component": {"component_type", "blood_group"},
            "donor": {"donor_reference", "eligibility_review"},
            "donation": {"donor_reference", "donated_at", "volume_ml"},
            "inventory": {"component_type", "blood_group", "units", "expiry_date"},
            "compatibility_test": {
                "patient_blood_group", "donor_blood_group", "test_result"
            },
            "issue": {"component_id", "patient_link_id", "issued_at"},
            "return": {"issue_record_id", "return_reason"},
            "transfusion": {"issue_record_id", "started_at"},
            "reaction": {"transfusion_record_id", "reaction_description"},
        },
        "optional_patient": {
            "blood_component", "donor", "donation", "inventory"
        },
    },
    "physiotherapy": {
        "roles": {"department_lead", "clinician", "physiotherapist"},
        "types": {
            "functional_assessment": {"assessment"},
            "rehabilitation_plan": {"goals", "plan"},
            "treatment_session": {"session_at", "interventions"},
            "progress": {"progress_note"},
            "discharge": {"outcome", "follow_up_required"},
            "follow_up": {"follow_up_at", "note"},
        },
        "optional_patient": set(),
    },
    "theatre": {
        "roles": {"department_lead", "clinician", "nurse", "technician", "surgeon"},
        "types": {
            "theatre_schedule": {"scheduled_at", "procedure"},
            "surgical_case": {"procedure", "surgeon_user_id"},
            "preoperative_checklist": {"checklist"},
            "operative_record": {"procedure", "operative_findings"},
            "postoperative_note": {"postoperative_note"},
            "consumable": {"item", "quantity"},
        },
        "optional_patient": {"consumable"},
    },
    "emergency": {
        "roles": {"department_lead", "clinician", "nurse", "emergency_clinician"},
        "types": {
            "arrival": {"arrived_at", "arrival_mode"},
            "triage": {"triage_level", "assessment"},
            "observation": {"observation_type", "value"},
            "intervention": {"intervention", "performed_at"},
            "disposition": {"disposition", "decision_at"},
        },
        "optional_patient": set(),
    },
}

VALID_STATUSES = {
    "draft", "submitted", "in_progress", "verified",
    "completed", "cancelled", "rejected",
}

TRANSITIONS = {
    ("draft", "submit"): "submitted",
    ("submitted", "process"): "in_progress",
    ("in_progress", "process"): "in_progress",
    ("in_progress", "verify"): "verified",
    ("verified", "complete"): "completed",
    ("submitted", "reject"): "rejected",
    ("in_progress", "reject"): "rejected",
    ("draft", "cancel"): "cancelled",
    ("submitted", "cancel"): "cancelled",
}

VERIFY_ROLES = {
    "doctors": {"department_lead", "clinician"},
    "nursing": {"department_lead", "nurse"},
    "laboratory": {"department_lead", "technician", "laboratory_technician"},
    "pharmacy": {"department_lead", "pharmacist"},
    "radiology": {"department_lead", "technician", "radiologist"},
    "blood_bank": {"department_lead", "technician", "blood_bank_technician"},
    "physiotherapy": {"department_lead", "clinician", "physiotherapist"},
    "theatre": {"department_lead", "clinician", "surgeon"},
    "emergency": {"department_lead", "clinician", "emergency_clinician"},
}


def _module_config(module_code: str) -> dict[str, Any]:
    config = MODULES.get(module_code)
    if config is None:
        raise HTTPException(status_code=404, detail="Clinical module not found.")
    return config


def _membership(db: Session, user: User, hospital_id: int) -> HospitalMembership:
    return require_hospital_membership(db, user, hospital_id)


def _assignment(
    db: Session,
    user: User,
    hospital_id: int,
    department_id: int,
    module_code: str,
) -> StaffDepartmentAssignment:
    config = _module_config(module_code)
    _membership(db, user, hospital_id)

    department = db.scalar(
        select(Department).where(
            Department.id == department_id,
            Department.hospital_id == hospital_id,
            Department.is_active.is_(True),
        )
    )
    if department is None:
        raise HTTPException(status_code=404, detail="Department not found.")

    assignment = db.scalar(
        select(StaffDepartmentAssignment).where(
            StaffDepartmentAssignment.user_id == user.id,
            StaffDepartmentAssignment.department_id == department_id,
            StaffDepartmentAssignment.is_active.is_(True),
        )
    )
    if assignment is None or assignment.role not in config["roles"]:
        raise HTTPException(
            status_code=403,
            detail="Your active department assignment does not permit this module.",
        )
    return assignment


def _active_patient_link(
    db: Session,
    hospital_id: int,
    patient_link_id: int,
) -> PatientHospitalLink:
    link = db.scalar(
        select(PatientHospitalLink).where(
            PatientHospitalLink.id == patient_link_id,
            PatientHospitalLink.hospital_id == hospital_id,
            PatientHospitalLink.status == "active",
        )
    )
    if link is None:
        raise HTTPException(status_code=404, detail="Patient link not found.")
    patient = db.get(User, link.patient_id)
    if (
        patient is None
        or patient.role != "patient"
        or not patient.is_active
        or not patient.email_verified
    ):
        raise HTTPException(status_code=404, detail="Patient link not found.")
    return link


def _has_request_permission(
    db: Session,
    *,
    request: ServiceRequest,
    department_id: int,
    role: str,
    actions: set[str],
) -> bool:
    route = db.scalar(
        select(ServiceRequestRoute).where(
            ServiceRequestRoute.id == request.route_id,
            ServiceRequestRoute.hospital_id == request.hospital_id,
            ServiceRequestRoute.is_active.is_(True),
            ServiceRequestRoute.destination_department_id == department_id,
        )
    )
    if route is None:
        return False

    request_type = db.scalar(
        select(ServiceRequestType).where(
            ServiceRequestType.id == route.request_type_id,
            ServiceRequestType.hospital_id == request.hospital_id,
            ServiceRequestType.is_active.is_(True),
        )
    )
    if request_type is None:
        return False

    permission = db.scalar(
        select(ServiceRequestTypePermission).where(
            ServiceRequestTypePermission.hospital_id == request.hospital_id,
            ServiceRequestTypePermission.request_type_id == route.request_type_id,
            ServiceRequestTypePermission.department_id == department_id,
            ServiceRequestTypePermission.role == role,
            ServiceRequestTypePermission.action.in_(actions),
            ServiceRequestTypePermission.is_allowed.is_(True),
        )
    )
    return permission is not None


def _validate_record_context(
    db: Session,
    *,
    hospital_id: int,
    department_id: int,
    module_code: str,
    record_type: str,
    patient_link_id: int | None,
    encounter_id: int | None,
    service_request_id: int | None,
    user: User,
    role: str,
) -> None:
    config = _module_config(module_code)
    optional_patient = record_type in config["optional_patient"]

    if not optional_patient and (patient_link_id is None or encounter_id is None):
        raise HTTPException(
            status_code=422,
            detail="This record type requires a linked patient and encounter.",
        )

    if encounter_id is not None and patient_link_id is None:
        raise HTTPException(
            status_code=422,
            detail="An encounter must be associated with a patient link.",
        )

    if patient_link_id is not None:
        _active_patient_link(db, hospital_id, patient_link_id)

    if encounter_id is not None:
        encounter = db.scalar(
            select(PatientEncounter).where(
                PatientEncounter.id == encounter_id,
                PatientEncounter.hospital_id == hospital_id,
                PatientEncounter.patient_hospital_link_id == patient_link_id,
                PatientEncounter.status.notin_(["completed", "cancelled"]),
            )
        )
        if encounter is None:
            raise HTTPException(
                status_code=404,
                detail="Active encounter not found for this hospital patient.",
            )

        if service_request_id is None:
            if encounter.department_id != department_id:
                raise HTTPException(
                    status_code=403,
                    detail="Cross-department clinical access requires an authorized service request.",
                )
            care_team = db.scalar(
                select(EncounterCareTeam).where(
                    EncounterCareTeam.encounter_id == encounter.id,
                    EncounterCareTeam.user_id == user.id,
                    EncounterCareTeam.is_active.is_(True),
                )
            )
            if care_team is None:
                raise HTTPException(
                    status_code=403,
                    detail="You must be an active member of this encounter's care team.",
                )
        else:
            request = db.scalar(
                select(ServiceRequest).where(
                    ServiceRequest.id == service_request_id,
                    ServiceRequest.hospital_id == hospital_id,
                    ServiceRequest.patient_hospital_link_id == patient_link_id,
                    ServiceRequest.encounter_id == encounter_id,
                    ServiceRequest.status.notin_(["cancelled", "rejected", "completed"]),
                )
            )
            if request is None or not _has_request_permission(
                db,
                request=request,
                department_id=department_id,
                role=role,
                actions={"process", "respond", "complete"},
            ):
                raise HTTPException(
                    status_code=403,
                    detail="The interdepartmental request does not authorize this record.",
                )
    elif service_request_id is not None:
        raise HTTPException(
            status_code=422,
            detail="A service-request-linked clinical record must include its patient and encounter.",
        )


def _validate_details(module_code: str, record_type: str, details: dict[str, Any]) -> None:
    config = _module_config(module_code)
    required = config["types"].get(record_type)
    if required is None:
        raise HTTPException(
            status_code=422,
            detail="Record type is not supported by this module.",
        )

    if not isinstance(details, dict) or not details:
        raise HTTPException(status_code=422, detail="Record details are required.")

    missing = sorted(
        key for key in required
        if key not in details or details[key] is None or details[key] == ""
    )
    if missing:
        raise HTTPException(
            status_code=422,
            detail={"message": "Required record fields are missing.", "fields": missing},
        )

    try:
        encoded = json.dumps(details, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=422,
            detail="Record details must contain valid JSON values.",
        )
    if len(encoded.encode("utf-8")) > 20000:
        raise HTTPException(
            status_code=413,
            detail="Record details exceed the 20 KB limit.",
        )


def _can_access_record(
    db: Session,
    *,
    record: ClinicalModuleRecord,
    user: User,
) -> StaffDepartmentAssignment | None:
    config = _module_config(record.module_code)
    if (
        not user.is_active
        or not user.email_verified
        or user.role != "hospital_staff"
    ):
        return None
    active_membership = db.scalar(
        select(HospitalMembership).where(
            HospitalMembership.user_id == user.id,
            HospitalMembership.hospital_id == record.hospital_id,
            HospitalMembership.is_active.is_(True),
        )
    )
    if (
        active_membership is None
        or active_membership.role not in {
            "hospital_admin", "doctor", "staff", "referral_coordinator"
        }
    ):
        return None
    active_department = db.scalar(
        select(Department).where(
            Department.id == record.department_id,
            Department.hospital_id == record.hospital_id,
            Department.is_active.is_(True),
        )
    )
    if active_department is None:
        return None
    link = None
    if record.patient_hospital_link_id is not None:
        link = db.scalar(
            select(PatientHospitalLink).where(
                PatientHospitalLink.id == record.patient_hospital_link_id,
                PatientHospitalLink.hospital_id == record.hospital_id,
                PatientHospitalLink.status == "active",
            )
        )
        if link is None:
            return None
        patient = db.get(User, link.patient_id)
        if (
            patient is None
            or patient.role != "patient"
            or not patient.is_active
            or not patient.email_verified
        ):
            return None

    assignment = db.scalar(
        select(StaffDepartmentAssignment).where(
            StaffDepartmentAssignment.user_id == user.id,
            StaffDepartmentAssignment.department_id == record.department_id,
            StaffDepartmentAssignment.is_active.is_(True),
        )
    )
    if assignment is None or assignment.role not in config["roles"]:
        return None

    if record.encounter_id is None:
        return assignment

    if record.service_request_id is not None:
        request = db.get(ServiceRequest, record.service_request_id)
        if (
            request is None
            or request.hospital_id != record.hospital_id
        ):
            return None
        if _has_request_permission(
            db,
            request=request,
            department_id=record.department_id,
            role=assignment.role,
            actions={"acknowledge", "process", "respond", "complete"},
        ):
            return assignment
        return None

    care_team = db.scalar(
        select(EncounterCareTeam).where(
            EncounterCareTeam.encounter_id == record.encounter_id,
            EncounterCareTeam.user_id == user.id,
            EncounterCareTeam.is_active.is_(True),
        )
    )
    return assignment if care_team is not None else None


def _response(record: ClinicalModuleRecord) -> ClinicalModuleRecordResponse:
    return ClinicalModuleRecordResponse(
        id=record.id,
        hospital_id=record.hospital_id,
        module_code=record.module_code,
        record_type=record.record_type,
        department_id=record.department_id,
        patient_hospital_link_id=record.patient_hospital_link_id,
        encounter_id=record.encounter_id,
        service_request_id=record.service_request_id,
        created_by_user_id=record.created_by_user_id,
        assigned_to_user_id=record.assigned_to_user_id,
        verified_by_user_id=record.verified_by_user_id,
        title=record.title,
        details=record.details,
        priority=record.priority,
        status=record.status,
        verified_at=record.verified_at,
        completed_at=record.completed_at,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _get_record(
    db: Session,
    hospital_id: int,
    module_code: str,
    record_id: int,
) -> ClinicalModuleRecord:
    record = db.scalar(
        select(ClinicalModuleRecord).where(
            ClinicalModuleRecord.id == record_id,
            ClinicalModuleRecord.hospital_id == hospital_id,
            ClinicalModuleRecord.module_code == module_code,
        )
    )
    if record is None:
        raise HTTPException(status_code=404, detail="Clinical module record not found.")
    return record


def _audit(
    db: Session,
    user: User,
    hospital_id: int,
    record: ClinicalModuleRecord,
    action: str,
) -> None:
    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=hospital_id,
        action=action,
        resource_type=f"{record.module_code}_record",
        resource_id=record.id,
    )


@router.post(
    "/{module_code}/records",
    response_model=ClinicalModuleRecordResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_module_record(
    hospital_id: int,
    module_code: str,
    payload: ClinicalModuleCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    config = _module_config(module_code)
    assignment = _assignment(
        db, user, hospital_id, payload.department_id, module_code
    )
    record_type = payload.record_type.strip().lower()
    _validate_details(module_code, record_type, payload.details)
    _validate_record_context(
        db,
        hospital_id=hospital_id,
        department_id=payload.department_id,
        module_code=module_code,
        record_type=record_type,
        patient_link_id=payload.patient_hospital_link_id,
        encounter_id=payload.encounter_id,
        service_request_id=payload.service_request_id,
        user=user,
        role=assignment.role,
    )

    record = ClinicalModuleRecord(
        hospital_id=hospital_id,
        module_code=module_code,
        record_type=record_type,
        department_id=payload.department_id,
        patient_hospital_link_id=payload.patient_hospital_link_id,
        encounter_id=payload.encounter_id,
        service_request_id=payload.service_request_id,
        created_by_user_id=user.id,
        title=payload.title,
        details=payload.details,
        priority=payload.priority,
        status="draft",
    )
    db.add(record)
    try:
        db.flush()
        db.add(
            ClinicalModuleEvent(
                hospital_id=hospital_id,
                record_id=record.id,
                actor_user_id=user.id,
                event_type="created",
                previous_status=None,
                new_status="draft",
                note="",
            )
        )
        _audit(db, user, hospital_id, record, f"{module_code}.record.create")

        # Notify only the originator of the linked interdepartmental request.
        if payload.service_request_id is not None:
            request = db.get(ServiceRequest, payload.service_request_id)
            if request and request.created_by_user_id != user.id:
                recipient = db.get(User, request.created_by_user_id)
                recipient_membership = (
                    db.scalar(
                        select(HospitalMembership).where(
                            HospitalMembership.user_id == recipient.id,
                            HospitalMembership.hospital_id == hospital_id,
                            HospitalMembership.is_active.is_(True),
                        )
                    )
                    if recipient is not None
                    else None
                )
                if (
                    recipient is not None
                    and recipient.is_active
                    and recipient.email_verified
                    and recipient_membership is not None
                ):
                    db.add(
                        Notification(
                            recipient_user_id=recipient.id,
                            hospital_id=hospital_id,
                            event_type="clinical_module_record_created",
                            title="Department response available",
                            message="A department has added a response to your service request.",
                            resource_type="clinical_module_record",
                            resource_id=record.id,
                        )
                    )

        # Critical-result alerts go only to active clinical care-team members.
        # The message deliberately contains no patient identifiers or result values.
        if module_code == "laboratory" and record_type == "critical_result":
            encounter = db.get(PatientEncounter, payload.encounter_id)
            if encounter is not None:
                recipients = db.execute(
                    select(User)
                    .join(
                        EncounterCareTeam,
                        EncounterCareTeam.user_id == User.id,
                    )
                    .join(
                        StaffDepartmentAssignment,
                        StaffDepartmentAssignment.user_id == User.id,
                    )
                    .join(
                        HospitalMembership,
                        HospitalMembership.user_id == User.id,
                    )
                    .join(
                        Department,
                        Department.id == StaffDepartmentAssignment.department_id,
                    )
                    .where(
                        EncounterCareTeam.encounter_id == encounter.id,
                        EncounterCareTeam.is_active.is_(True),
                        StaffDepartmentAssignment.department_id == encounter.department_id,
                        StaffDepartmentAssignment.is_active.is_(True),
                        Department.is_active.is_(True),
                        Department.hospital_id == hospital_id,
                        StaffDepartmentAssignment.role.in_(
                            {"department_lead", "clinician"}
                        ),
                        HospitalMembership.hospital_id == hospital_id,
                        HospitalMembership.is_active.is_(True),
                        User.role == "hospital_staff",
                        User.is_active.is_(True),
                        User.email_verified.is_(True),
                        User.id != user.id,
                    )
                    .distinct()
                ).scalars().all()

                for clinician in recipients:
                    db.add(
                        Notification(
                            recipient_user_id=clinician.id,
                            hospital_id=hospital_id,
                            event_type="critical_lab_result",
                            title="Critical laboratory result requires review",
                            message="A critical laboratory result has been recorded and requires clinical review.",
                            resource_type="clinical_module_record",
                            resource_id=record.id,
                        )
                    )


        db.commit()
        db.refresh(record)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="The clinical record conflicts with existing hospital data.",
        )
    return _response(record)


@router.get(
    "/{module_code}/records",
    response_model=list[ClinicalModuleRecordResponse],
)
def list_module_records(
    hospital_id: int,
    module_code: str,
    department_id: int = Query(gt=0),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _assignment(db, user, hospital_id, department_id, module_code)

    query = select(ClinicalModuleRecord).where(
        ClinicalModuleRecord.hospital_id == hospital_id,
        ClinicalModuleRecord.module_code == module_code,
        ClinicalModuleRecord.department_id == department_id,
    )
    if status_filter is not None:
        if status_filter not in VALID_STATUSES:
            raise HTTPException(status_code=422, detail="Invalid record status.")
        query = query.where(ClinicalModuleRecord.status == status_filter)

    candidates = db.scalars(
        query.order_by(
            ClinicalModuleRecord.created_at.desc(),
            ClinicalModuleRecord.id.desc(),
        ).limit(min(limit + offset + 100, 500))
    ).all()

    accessible = [
        item for item in candidates
        if _can_access_record(db, record=item, user=user) is not None
    ]
    selected = accessible[offset:offset + limit]

    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=hospital_id,
        action=f"{module_code}.record.list",
        resource_type=f"{module_code}_record_search",
        resource_id=None,
    )
    db.commit()
    return [_response(item) for item in selected]


@router.get(
    "/{module_code}/records/{record_id}",
    response_model=ClinicalModuleRecordResponse,
)
def get_module_record(
    hospital_id: int,
    module_code: str,
    record_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _module_config(module_code)
    record = _get_record(db, hospital_id, module_code, record_id)
    if _can_access_record(db, record=record, user=user) is None:
        raise HTTPException(status_code=404, detail="Clinical module record not found.")
    _audit(db, user, hospital_id, record, f"{module_code}.record.view")
    db.commit()
    return _response(record)


@router.patch(
    "/{module_code}/records/{record_id}",
    response_model=ClinicalModuleRecordResponse,
)
def update_module_record(
    hospital_id: int,
    module_code: str,
    record_id: int,
    payload: ClinicalModuleUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    record = db.scalar(
        select(ClinicalModuleRecord)
        .where(
            ClinicalModuleRecord.id == record_id,
            ClinicalModuleRecord.hospital_id == hospital_id,
            ClinicalModuleRecord.module_code == module_code,
        )
        .with_for_update()
    )
    if record is None:
        raise HTTPException(status_code=404, detail="Clinical module record not found.")
    assignment = _can_access_record(db, record=record, user=user)
    if assignment is None:
        raise HTTPException(status_code=404, detail="Clinical module record not found.")
    if record.status != "draft":
        raise HTTPException(
            status_code=409,
            detail="Only draft records can be edited.",
        )
    if record.created_by_user_id != user.id and assignment.role != "department_lead":
        raise HTTPException(
            status_code=403,
            detail="Only the record creator or department lead can edit a draft.",
        )

    changes = payload.model_dump(exclude_unset=True)
    if "details" in changes:
        _validate_details(module_code, record.record_type, changes["details"])
        record.details = changes["details"]
    if changes.get("title") is not None:
        record.title = changes["title"]
    if changes.get("priority") is not None:
        record.priority = changes["priority"]
    record.updated_at = utcnow()

    _audit(db, user, hospital_id, record, f"{module_code}.record.update")
    db.commit()
    db.refresh(record)
    return _response(record)


@router.post(
    "/{module_code}/records/{record_id}/transitions",
    response_model=ClinicalModuleRecordResponse,
)
def transition_module_record(
    hospital_id: int,
    module_code: str,
    record_id: int,
    payload: ClinicalModuleTransitionRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    record = db.scalar(
        select(ClinicalModuleRecord)
        .where(
            ClinicalModuleRecord.id == record_id,
            ClinicalModuleRecord.hospital_id == hospital_id,
            ClinicalModuleRecord.module_code == module_code,
        )
        .with_for_update()
    )
    if record is None:
        raise HTTPException(status_code=404, detail="Clinical module record not found.")
    assignment = _can_access_record(db, record=record, user=user)
    if assignment is None:
        raise HTTPException(status_code=404, detail="Clinical module record not found.")

    if (
        payload.action == "verify"
        and record.created_by_user_id == user.id
    ):
        raise HTTPException(
            status_code=403,
            detail="A record must be verified by a different authorized staff member.",
        )

    new_status = TRANSITIONS.get((record.status, payload.action))
    if new_status is None:
        raise HTTPException(
            status_code=409,
            detail="This lifecycle transition is not allowed.",
        )

    if payload.action == "submit" and record.created_by_user_id != user.id:
        raise HTTPException(
            status_code=403,
            detail="Only the record creator can submit a draft.",
        )
    if payload.action == "verify":
        if assignment.role not in VERIFY_ROLES[module_code]:
            raise HTTPException(
                status_code=403,
                detail="Your department role cannot verify this record.",
            )
        record.verified_by_user_id = user.id
        record.verified_at = utcnow()
    if payload.action == "complete" and record.verified_at is None:
        raise HTTPException(
            status_code=409,
            detail="A record must be verified before completion.",
        )
    if payload.action == "cancel":
        if record.created_by_user_id != user.id and assignment.role != "department_lead":
            raise HTTPException(
                status_code=403,
                detail="Only the creator or department lead can cancel this record.",
            )
    if payload.action == "reject" and assignment.role != "department_lead":
        raise HTTPException(
            status_code=403,
            detail="Only a department lead can reject this record.",
        )

    previous = record.status
    record.status = new_status
    record.updated_at = utcnow()
    if new_status == "completed":
        record.completed_at = utcnow()

    db.add(
        ClinicalModuleEvent(
            hospital_id=hospital_id,
            record_id=record.id,
            actor_user_id=user.id,
            event_type=payload.action,
            previous_status=previous,
            new_status=new_status,
            note=payload.note,
        )
    )
    _audit(db, user, hospital_id, record, f"{module_code}.record.{payload.action}")
    db.commit()
    db.refresh(record)
    return _response(record)


@router.get(
    "/{module_code}/records/{record_id}/events",
    response_model=list[ClinicalModuleEventResponse],
)
def list_module_record_events(
    hospital_id: int,
    module_code: str,
    record_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    record = _get_record(db, hospital_id, module_code, record_id)
    if _can_access_record(db, record=record, user=user) is None:
        raise HTTPException(status_code=404, detail="Clinical module record not found.")

    events = db.scalars(
        select(ClinicalModuleEvent)
        .where(
            ClinicalModuleEvent.hospital_id == hospital_id,
            ClinicalModuleEvent.record_id == record_id,
        )
        .order_by(ClinicalModuleEvent.created_at, ClinicalModuleEvent.id)
    ).all()
    _audit(db, user, hospital_id, record, f"{module_code}.record.events.view")
    db.commit()
    return [
        ClinicalModuleEventResponse(
            id=item.id,
            record_id=item.record_id,
            actor_user_id=item.actor_user_id,
            event_type=item.event_type,
            previous_status=item.previous_status,
            new_status=item.new_status,
            note=item.note,
            created_at=item.created_at,
        )
        for item in events
    ]
