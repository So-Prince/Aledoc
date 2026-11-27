
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    Department,
    HospitalMembership,
    Notification,
    PatientEncounter,
    PatientHospitalLink,
    ServiceRequest,
    ServiceRequestEvent,
    ServiceRequestRoute,
    ServiceRequestType,
    ServiceRequestTypePermission,
    StaffDepartmentAssignment,
    User,
)
from app.permissions import require_hospital_membership, write_audit
from app.routers.auth import get_current_user
from app.schemas import (
    ServiceRequestCreateRequest,
    ServiceRequestEventResponse,
    ServiceRequestResponse,
    ServiceRequestTransitionRequest,
)


router = APIRouter(
    prefix="/api/hospitals/{hospital_id}/service-requests",
    tags=["interdepartmental service requests"],
)


VISIBLE_DESTINATION_ACTIONS = (
    "acknowledge",
    "process",
    "respond",
    "complete",
    "reject",
)

ACTIVE_STATUSES = {
    "created",
    "acknowledged",
    "in_progress",
    "responded",
}

TERMINAL_STATUSES = {
    "completed",
    "cancelled",
    "rejected",
}


TRANSITIONS = {
    ("created", "acknowledge"): "acknowledged",
    ("acknowledged", "process"): "in_progress",
    ("in_progress", "respond"): "responded",
    ("responded", "process"): "in_progress",
    ("responded", "complete"): "completed",
    ("created", "reject"): "rejected",
    ("acknowledged", "reject"): "rejected",
    ("in_progress", "reject"): "rejected",
    ("created", "cancel"): "cancelled",
    ("acknowledged", "cancel"): "cancelled",
    ("in_progress", "cancel"): "cancelled",
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def require_active_department_assignment(
    db: Session,
    user: User,
    hospital_id: int,
    department_id: int,
):
    require_hospital_membership(
        db,
        user,
        hospital_id,
    )

    department = db.scalar(
        select(Department).where(
            Department.id == department_id,
            Department.hospital_id == hospital_id,
            Department.is_active.is_(True),
        )
    )

    if department is None:
        raise HTTPException(
            status_code=404,
            detail="Department not found.",
        )

    assignment = db.scalar(
        select(StaffDepartmentAssignment).where(
            StaffDepartmentAssignment.user_id == user.id,
            StaffDepartmentAssignment.department_id == department_id,
            StaffDepartmentAssignment.is_active.is_(True),
        )
    )

    if assignment is None:
        raise HTTPException(
            status_code=403,
            detail="You do not have an active assignment in this department.",
        )

    return department, assignment


def require_request_permission(
    db: Session,
    *,
    hospital_id: int,
    request_type_id: int,
    department_id: int,
    role: str,
    action: str,
) -> None:
    permission = db.scalar(
        select(ServiceRequestTypePermission).where(
            ServiceRequestTypePermission.hospital_id == hospital_id,
            ServiceRequestTypePermission.request_type_id == request_type_id,
            ServiceRequestTypePermission.department_id == department_id,
            ServiceRequestTypePermission.role == role,
            ServiceRequestTypePermission.action == action,
        )
    )

    # No permission row means deny.
    # An explicit is_allowed=False also means deny.
    if permission is None or not permission.is_allowed:
        raise HTTPException(
            status_code=403,
            detail="Your department role is not permitted to perform this action.",
        )


def get_active_route(
    db: Session,
    hospital_id: int,
    route_id: int,
) -> ServiceRequestRoute:
    route = db.scalar(
        select(ServiceRequestRoute)
        .join(
            ServiceRequestType,
            ServiceRequestType.id == ServiceRequestRoute.request_type_id,
        )
        .where(
            ServiceRequestRoute.id == route_id,
            ServiceRequestRoute.hospital_id == hospital_id,
            ServiceRequestRoute.is_active.is_(True),
            ServiceRequestType.hospital_id == hospital_id,
            ServiceRequestType.is_active.is_(True),
        )
    )

    if route is None:
        raise HTTPException(
            status_code=404,
            detail="Active service-request route not found.",
        )

    return route


def get_service_request(
    db: Session,
    hospital_id: int,
    request_id: int,
    lock: bool = False,
) -> ServiceRequest:
    query = select(ServiceRequest).where(
        ServiceRequest.id == request_id,
        ServiceRequest.hospital_id == hospital_id,
    )

    if lock:
        query = query.with_for_update()

    item = db.scalar(query)

    if item is None:
        raise HTTPException(
            status_code=404,
            detail="Service request not found.",
        )

    return item


def get_request_route(
    db: Session,
    item: ServiceRequest,
) -> ServiceRequestRoute:
    route = db.scalar(
        select(ServiceRequestRoute).where(
            ServiceRequestRoute.id == item.route_id,
            ServiceRequestRoute.hospital_id == item.hospital_id,
        )
    )

    if route is None:
        raise HTTPException(
            status_code=404,
            detail="Service request route not found.",
        )

    return route


def can_view_request(
    db: Session,
    user: User,
    item: ServiceRequest,
    route: ServiceRequestRoute,
) -> bool:
    # The creator can view their own outgoing request while
    # their hospital membership remains active.
    if item.created_by_user_id == user.id:
        return True

    # Destination access requires all three:
    # active department assignment, active department,
    # and an explicitly granted request-type permission.
    destination_access = db.scalar(
        select(StaffDepartmentAssignment.id)
        .join(
            Department,
            Department.id == StaffDepartmentAssignment.department_id,
        )
        .join(
            ServiceRequestTypePermission,
            and_(
                ServiceRequestTypePermission.department_id
                == StaffDepartmentAssignment.department_id,
                ServiceRequestTypePermission.role
                == StaffDepartmentAssignment.role,
            ),
        )
        .where(
            StaffDepartmentAssignment.user_id == user.id,
            StaffDepartmentAssignment.department_id
            == route.destination_department_id,
            StaffDepartmentAssignment.is_active.is_(True),
            Department.hospital_id == item.hospital_id,
            Department.is_active.is_(True),
            ServiceRequestTypePermission.hospital_id == item.hospital_id,
            ServiceRequestTypePermission.request_type_id == route.request_type_id,
            ServiceRequestTypePermission.action.in_(
                VISIBLE_DESTINATION_ACTIONS
            ),
            ServiceRequestTypePermission.is_allowed.is_(True),
        )
    )

    return destination_access is not None


def require_request_visibility(
    db: Session,
    user: User,
    item: ServiceRequest,
    route: ServiceRequestRoute,
) -> None:
    require_hospital_membership(
        db,
        user,
        item.hospital_id,
    )

    if not can_view_request(db, user, item, route):
        raise HTTPException(
            status_code=404,
            detail="Service request not found.",
        )


def add_request_event(
    db: Session,
    *,
    hospital_id: int,
    request_id: int,
    actor_user_id: int,
    event_type: str,
    previous_status: str | None = None,
    new_status: str | None = None,
    note: str = "",
) -> None:
    db.add(
        ServiceRequestEvent(
            hospital_id=hospital_id,
            service_request_id=request_id,
            actor_user_id=actor_user_id,
            event_type=event_type,
            previous_status=previous_status,
            new_status=new_status,
            note=note,
        )
    )


def notify_user(
    db: Session,
    *,
    recipient_user_id: int,
    hospital_id: int,
    event_type: str,
    title: str,
    message: str,
    request_id: int,
) -> None:
    db.add(
        Notification(
            recipient_user_id=recipient_user_id,
            hospital_id=hospital_id,
            event_type=event_type,
            title=title,
            message=message,
            resource_type="service_request",
            resource_id=request_id,
        )
    )


def notify_destination_department(
    db: Session,
    *,
    hospital_id: int,
    department_id: int,
    request_type_id: int,
    request_id: int,
) -> None:
    # Notify only active, verified destination staff with
    # explicit acknowledgement or processing permission.
    eligible_users = db.execute(
        select(StaffDepartmentAssignment.user_id)
        .join(
            User,
            User.id == StaffDepartmentAssignment.user_id,
        )
        .join(
            HospitalMembership,
            HospitalMembership.user_id == User.id,
        )
        .join(
            ServiceRequestTypePermission,
            and_(
                ServiceRequestTypePermission.department_id
                == StaffDepartmentAssignment.department_id,
                ServiceRequestTypePermission.role
                == StaffDepartmentAssignment.role,
            ),
        )
        .where(
            StaffDepartmentAssignment.department_id == department_id,
            StaffDepartmentAssignment.is_active.is_(True),
            HospitalMembership.hospital_id == hospital_id,
            HospitalMembership.is_active.is_(True),
            User.role == "hospital_staff",
            User.is_active.is_(True),
            User.email_verified.is_(True),
            ServiceRequestTypePermission.hospital_id == hospital_id,
            ServiceRequestTypePermission.request_type_id == request_type_id,
            ServiceRequestTypePermission.action.in_(
                ("acknowledge", "process")
            ),
            ServiceRequestTypePermission.is_allowed.is_(True),
        )
        .distinct()
    ).all()

    for (user_id,) in eligible_users:
        notify_user(
            db,
            recipient_user_id=user_id,
            hospital_id=hospital_id,
            event_type="service_request.created",
            title="New department request",
            message="A new request has been routed to your department.",
            request_id=request_id,
        )


def build_request_response(
    item: ServiceRequest,
) -> ServiceRequestResponse:
    return ServiceRequestResponse(
        id=item.id,
        hospital_id=item.hospital_id,
        route_id=item.route_id,
        patient_hospital_link_id=item.patient_hospital_link_id,
        encounter_id=item.encounter_id,
        created_by_user_id=item.created_by_user_id,
        assigned_to_user_id=item.assigned_to_user_id,
        priority=item.priority,
        status=item.status,
        summary=item.summary,
        requested_at=item.requested_at,
        due_at=item.due_at,
        completed_at=item.completed_at,
        updated_at=item.updated_at,
    )


@router.post(
    "",
    response_model=ServiceRequestResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_service_request(
    hospital_id: int,
    payload: ServiceRequestCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    route = get_active_route(
        db,
        hospital_id,
        payload.route_id,
    )

    _, assignment = require_active_department_assignment(
        db,
        user,
        hospital_id,
        route.source_department_id,
    )

    require_request_permission(
        db,
        hospital_id=hospital_id,
        request_type_id=route.request_type_id,
        department_id=route.source_department_id,
        role=assignment.role,
        action="create",
    )

    request_type = db.scalar(
        select(ServiceRequestType).where(
            ServiceRequestType.id == route.request_type_id,
            ServiceRequestType.hospital_id == hospital_id,
            ServiceRequestType.is_active.is_(True),
        )
    )

    if request_type is None:
        raise HTTPException(
            status_code=404,
            detail="Active service-request type not found.",
        )

    if (
        request_type.requires_patient
        and payload.patient_hospital_link_id is None
    ):
        raise HTTPException(
            status_code=422,
            detail="This request type requires a patient link.",
        )

    if (
        request_type.requires_encounter
        and payload.encounter_id is None
    ):
        raise HTTPException(
            status_code=422,
            detail="This request type requires an encounter.",
        )

    if payload.encounter_id and not payload.patient_hospital_link_id:
        raise HTTPException(
            status_code=422,
            detail="An encounter requires a patient link.",
        )

    if payload.patient_hospital_link_id is not None:
        patient_link = db.scalar(
            select(PatientHospitalLink).where(
                PatientHospitalLink.id == payload.patient_hospital_link_id,
                PatientHospitalLink.hospital_id == hospital_id,
                PatientHospitalLink.status == "active",
            )
        )

        if patient_link is None:
            raise HTTPException(
                status_code=404,
                detail="Active patient link not found.",
            )

    if payload.encounter_id is not None:
        encounter = db.scalar(
            select(PatientEncounter).where(
                PatientEncounter.id == payload.encounter_id,
                PatientEncounter.patient_hospital_link_id
                == payload.patient_hospital_link_id,
                PatientEncounter.hospital_id == hospital_id,
            )
        )

        if encounter is None:
            raise HTTPException(
                status_code=404,
                detail="Encounter not found for this patient link.",
            )

        if encounter.status in {"completed", "cancelled"}:
            raise HTTPException(
                status_code=409,
                detail="Requests cannot be created for a closed encounter.",
            )

    item = ServiceRequest(
        hospital_id=hospital_id,
        route_id=route.id,
        patient_hospital_link_id=payload.patient_hospital_link_id,
        encounter_id=payload.encounter_id,
        created_by_user_id=user.id,
        priority=payload.priority,
        status="created",
        summary=payload.summary,
        due_at=payload.due_at,
    )

    try:
        db.add(item)
        db.flush()

        add_request_event(
            db,
            hospital_id=hospital_id,
            request_id=item.id,
            actor_user_id=user.id,
            event_type="created",
            new_status="created",
        )

        notify_destination_department(
            db,
            hospital_id=hospital_id,
            department_id=route.destination_department_id,
            request_type_id=route.request_type_id,
            request_id=item.id,
        )

        write_audit(
            db,
            actor_user_id=user.id,
            hospital_id=hospital_id,
            action="service_request.create",
            resource_type="service_request",
            resource_id=item.id,
        )

        db.commit()
        db.refresh(item)

    except Exception:
        db.rollback()
        raise

    return build_request_response(item)


@router.get(
    "",
    response_model=list[ServiceRequestResponse],
)
def list_service_requests(
    hospital_id: int,
    department_id: int,
    status_filter: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_membership(
        db,
        user,
        hospital_id,
    )

    # Listing requires an active assignment in the requested department.
    require_active_department_assignment(
        db,
        user,
        hospital_id,
        department_id,
    )

    query = (
        select(ServiceRequest)
        .join(
            ServiceRequestRoute,
            and_(
                ServiceRequestRoute.id == ServiceRequest.route_id,
                ServiceRequestRoute.hospital_id == ServiceRequest.hospital_id,
            ),
        )
        .where(
            ServiceRequest.hospital_id == hospital_id,
            or_(
                and_(
                    ServiceRequestRoute.source_department_id == department_id,
                    ServiceRequest.created_by_user_id == user.id,
                ),
                ServiceRequestRoute.destination_department_id == department_id,
            ),
        )
    )

    if status_filter is not None:
        if status_filter not in ACTIVE_STATUSES | TERMINAL_STATUSES:
            raise HTTPException(
                status_code=422,
                detail="Invalid service-request status filter.",
            )

        query = query.where(
            ServiceRequest.status == status_filter
        )

    items = db.scalars(
        query.order_by(ServiceRequest.requested_at.desc())
    ).all()

    # Apply the same per-request visibility rule used by the detail endpoint.
    visible_items = []

    for item in items:
        route = get_request_route(db, item)

        if can_view_request(db, user, item, route):
            visible_items.append(build_request_response(item))

    return visible_items


@router.get(
    "/{request_id}",
    response_model=ServiceRequestResponse,
)
def read_service_request(
    hospital_id: int,
    request_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    item = get_service_request(
        db,
        hospital_id,
        request_id,
    )

    route = get_request_route(db, item)

    require_request_visibility(
        db,
        user,
        item,
        route,
    )

    return build_request_response(item)


@router.post(
    "/{request_id}/transition",
    response_model=ServiceRequestResponse,
)
def transition_service_request(
    hospital_id: int,
    request_id: int,
    payload: ServiceRequestTransitionRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    item = get_service_request(
        db,
        hospital_id,
        request_id,
        lock=True,
    )

    route = get_request_route(db, item)

    if payload.action == "cancel":
        department_id = route.source_department_id
    else:
        department_id = route.destination_department_id

    _, assignment = require_active_department_assignment(
        db,
        user,
        hospital_id,
        department_id,
    )

    require_request_permission(
        db,
        hospital_id=hospital_id,
        request_type_id=route.request_type_id,
        department_id=department_id,
        role=assignment.role,
        action=payload.action,
    )

    # Only the original requester can cancel their request.
    # Other source-department staff cannot cancel it on their behalf.
    if payload.action == "cancel" and item.created_by_user_id != user.id:
        raise HTTPException(
            status_code=403,
            detail="Only the request creator can cancel this request.",
        )

    # If assigned, only that staff member can process it.
    if (
        payload.action != "cancel"
        and item.assigned_to_user_id is not None
        and item.assigned_to_user_id != user.id
    ):
        raise HTTPException(
            status_code=403,
            detail="This request is assigned to another staff member.",
        )

    transition_key = (item.status, payload.action)
    new_status = TRANSITIONS.get(transition_key)

    if new_status is None:
        raise HTTPException(
            status_code=409,
            detail="This action is not allowed for the current request status.",
        )

    previous_status = item.status
    item.status = new_status
    item.updated_at = utcnow()

    if new_status == "completed":
        item.completed_at = utcnow()

    add_request_event(
        db,
        hospital_id=hospital_id,
        request_id=item.id,
        actor_user_id=user.id,
        event_type=payload.action,
        previous_status=previous_status,
        new_status=new_status,
        note=payload.note,
    )

    # Notify the original requester, but do not send a notification
    # back to the same user who performed the action.
    if item.created_by_user_id != user.id:
        notify_user(
            db,
            recipient_user_id=item.created_by_user_id,
            hospital_id=hospital_id,
            event_type=f"service_request.{payload.action}",
            title="Department request updated",
            message=f"Your department request is now {new_status}.",
            request_id=item.id,
        )

    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=hospital_id,
        action=f"service_request.{payload.action}",
        resource_type="service_request",
        resource_id=item.id,
    )

    try:
        db.commit()
        db.refresh(item)
    except Exception:
        db.rollback()
        raise

    return build_request_response(item)


@router.get(
    "/{request_id}/events",
    response_model=list[ServiceRequestEventResponse],
)
def list_service_request_events(
    hospital_id: int,
    request_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    item = get_service_request(
        db,
        hospital_id,
        request_id,
    )

    route = get_request_route(db, item)

    require_request_visibility(
        db,
        user,
        item,
        route,
    )

    events = db.scalars(
        select(ServiceRequestEvent)
        .where(
            ServiceRequestEvent.service_request_id == request_id,
            ServiceRequestEvent.hospital_id == hospital_id,
        )
        .order_by(
            ServiceRequestEvent.created_at,
            ServiceRequestEvent.id,
        )
    ).all()

    return [
        ServiceRequestEventResponse(
            id=event.id,
            service_request_id=event.service_request_id,
            actor_user_id=event.actor_user_id,
            event_type=event.event_type,
            previous_status=event.previous_status,
            new_status=event.new_status,
            note=event.note,
            created_at=event.created_at,
        )
        for event in events
    ]
