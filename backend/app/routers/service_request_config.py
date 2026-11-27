
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    Department,
    ServiceRequestRoute,
    ServiceRequestType,
    ServiceRequestTypePermission,
    User,
)
from app.permissions import require_hospital_membership, write_audit
from app.routers.auth import get_current_user
from app.schemas import (
    ServiceRequestPermissionCreateRequest,
    ServiceRequestPermissionResponse,
    ServiceRequestRouteCreateRequest,
    ServiceRequestRouteResponse,
    ServiceRequestTypeCreateRequest,
    ServiceRequestTypeResponse,
)


router = APIRouter(
    prefix="/api/hospitals/{hospital_id}/service-request-config",
    tags=["service request configuration"],
)


DEPARTMENT_ROLES = {
    "department_lead",
    "clinician",
    "nurse",
    "technician",
    "pharmacist",
    "administrative_staff",
}

SERVICE_REQUEST_ACTIONS = {
    "create",
    "acknowledge",
    "process",
    "respond",
    "complete",
    "reject",
    "cancel",
}


def require_config_admin(
    db: Session,
    user: User,
    hospital_id: int,
):
    """Only an active hospital administrator can configure request workflows."""
    return require_hospital_membership(
        db,
        user,
        hospital_id,
        allowed_roles={"hospital_admin"},
    )


def get_request_type(
    db: Session,
    hospital_id: int,
    request_type_id: int,
    *,
    active_only: bool = True,
) -> ServiceRequestType:
    query = select(ServiceRequestType).where(
        ServiceRequestType.id == request_type_id,
        ServiceRequestType.hospital_id == hospital_id,
    )

    if active_only:
        query = query.where(
            ServiceRequestType.is_active.is_(True)
        )

    request_type = db.scalar(query)

    if request_type is None:
        raise HTTPException(
            status_code=404,
            detail="Service request type not found.",
        )

    return request_type


def get_department(
    db: Session,
    hospital_id: int,
    department_id: int,
) -> Department:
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
            detail="Active department not found in this hospital.",
        )

    return department


def build_type_response(
    item: ServiceRequestType,
) -> ServiceRequestTypeResponse:
    return ServiceRequestTypeResponse(
        id=item.id,
        hospital_id=item.hospital_id,
        code=item.code,
        name=item.name,
        description=item.description,
        requires_patient=item.requires_patient,
        requires_encounter=item.requires_encounter,
        is_active=item.is_active,
    )


def build_route_response(
    item: ServiceRequestRoute,
) -> ServiceRequestRouteResponse:
    return ServiceRequestRouteResponse(
        id=item.id,
        hospital_id=item.hospital_id,
        request_type_id=item.request_type_id,
        source_department_id=item.source_department_id,
        destination_department_id=item.destination_department_id,
        is_active=item.is_active,
    )


def build_permission_response(
    item: ServiceRequestTypePermission,
) -> ServiceRequestPermissionResponse:
    return ServiceRequestPermissionResponse(
        id=item.id,
        hospital_id=item.hospital_id,
        request_type_id=item.request_type_id,
        department_id=item.department_id,
        role=item.role,
        action=item.action,
        is_allowed=item.is_allowed,
    )


@router.post(
    "/request-types",
    response_model=ServiceRequestTypeResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_service_request_type(
    hospital_id: int,
    payload: ServiceRequestTypeCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_config_admin(db, user, hospital_id)

    if payload.requires_encounter and not payload.requires_patient:
        raise HTTPException(
            status_code=422,
            detail="A request requiring an encounter must also require a patient.",
        )

    item = ServiceRequestType(
        hospital_id=hospital_id,
        code=payload.code,
        name=payload.name,
        description=payload.description,
        requires_patient=payload.requires_patient,
        requires_encounter=payload.requires_encounter,
        is_active=True,
    )

    db.add(item)

    try:
        db.flush()

        write_audit(
            db,
            actor_user_id=user.id,
            hospital_id=hospital_id,
            action="service_request_type.create",
            resource_type="service_request_type",
            resource_id=item.id,
        )

        db.commit()
        db.refresh(item)

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="A request type with this code already exists in this hospital.",
        )

    return build_type_response(item)


@router.get(
    "/request-types",
    response_model=list[ServiceRequestTypeResponse],
)
def list_service_request_types(
    hospital_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_membership(db, user, hospital_id)

    items = db.scalars(
        select(ServiceRequestType)
        .where(
            ServiceRequestType.hospital_id == hospital_id
        )
        .order_by(ServiceRequestType.name)
    ).all()

    return [build_type_response(item) for item in items]


@router.patch(
    "/request-types/{request_type_id}/deactivate",
    response_model=ServiceRequestTypeResponse,
)
def deactivate_service_request_type(
    hospital_id: int,
    request_type_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_config_admin(db, user, hospital_id)

    item = get_request_type(
        db,
        hospital_id,
        request_type_id,
    )

    item.is_active = False

    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=hospital_id,
        action="service_request_type.deactivate",
        resource_type="service_request_type",
        resource_id=item.id,
    )

    db.commit()
    db.refresh(item)

    return build_type_response(item)


@router.post(
    "/request-types/{request_type_id}/routes",
    response_model=ServiceRequestRouteResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_service_request_route(
    hospital_id: int,
    request_type_id: int,
    payload: ServiceRequestRouteCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_config_admin(db, user, hospital_id)

    get_request_type(db, hospital_id, request_type_id)

    if payload.source_department_id == payload.destination_department_id:
        raise HTTPException(
            status_code=422,
            detail="Source and destination departments must be different.",
        )

    get_department(db, hospital_id, payload.source_department_id)
    get_department(db, hospital_id, payload.destination_department_id)

    item = ServiceRequestRoute(
        hospital_id=hospital_id,
        request_type_id=request_type_id,
        source_department_id=payload.source_department_id,
        destination_department_id=payload.destination_department_id,
        is_active=True,
    )

    db.add(item)

    try:
        db.flush()

        write_audit(
            db,
            actor_user_id=user.id,
            hospital_id=hospital_id,
            action="service_request_route.create",
            resource_type="service_request_route",
            resource_id=item.id,
        )

        db.commit()
        db.refresh(item)

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="This route already exists for the request type.",
        )

    return build_route_response(item)


@router.get(
    "/request-types/{request_type_id}/routes",
    response_model=list[ServiceRequestRouteResponse],
)
def list_service_request_routes(
    hospital_id: int,
    request_type_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_membership(db, user, hospital_id)
    get_request_type(
        db,
        hospital_id,
        request_type_id,
        active_only=False,
    )

    items = db.scalars(
        select(ServiceRequestRoute)
        .where(
            ServiceRequestRoute.hospital_id == hospital_id,
            ServiceRequestRoute.request_type_id == request_type_id,
        )
        .order_by(ServiceRequestRoute.id)
    ).all()

    return [build_route_response(item) for item in items]


@router.patch(
    "/request-types/{request_type_id}/routes/{route_id}/deactivate",
    response_model=ServiceRequestRouteResponse,
)
def deactivate_service_request_route(
    hospital_id: int,
    request_type_id: int,
    route_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_config_admin(db, user, hospital_id)

    get_request_type(
        db,
        hospital_id,
        request_type_id,
        active_only=False,
    )

    item = db.scalar(
        select(ServiceRequestRoute).where(
            ServiceRequestRoute.id == route_id,
            ServiceRequestRoute.hospital_id == hospital_id,
            ServiceRequestRoute.request_type_id == request_type_id,
        )
    )

    if item is None:
        raise HTTPException(
            status_code=404,
            detail="Service request route not found.",
        )

    item.is_active = False

    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=hospital_id,
        action="service_request_route.deactivate",
        resource_type="service_request_route",
        resource_id=item.id,
    )

    db.commit()
    db.refresh(item)

    return build_route_response(item)


@router.post(
    "/request-types/{request_type_id}/permissions",
    response_model=ServiceRequestPermissionResponse,
)
def set_service_request_permission(
    hospital_id: int,
    request_type_id: int,
    payload: ServiceRequestPermissionCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_config_admin(db, user, hospital_id)

    get_request_type(db, hospital_id, request_type_id)
    get_department(db, hospital_id, payload.department_id)

    if payload.role not in DEPARTMENT_ROLES:
        raise HTTPException(
            status_code=422,
            detail="Unsupported department role.",
        )

    if payload.action not in SERVICE_REQUEST_ACTIONS:
        raise HTTPException(
            status_code=422,
            detail="Unsupported service request action.",
        )

    participating_route = db.scalar(
        select(ServiceRequestRoute.id).where(
            ServiceRequestRoute.hospital_id == hospital_id,
            ServiceRequestRoute.request_type_id == request_type_id,
            ServiceRequestRoute.is_active.is_(True),
            or_(
                ServiceRequestRoute.source_department_id
                == payload.department_id,
                ServiceRequestRoute.destination_department_id
                == payload.department_id,
            ),
        ).limit(1)
    )

    if participating_route is None:
        raise HTTPException(
            status_code=409,
            detail=(
                "The department must participate in an active route "
                "for this request type before permissions can be configured."
            ),
        )

    item = db.scalar(
        select(ServiceRequestTypePermission).where(
            ServiceRequestTypePermission.hospital_id == hospital_id,
            ServiceRequestTypePermission.request_type_id == request_type_id,
            ServiceRequestTypePermission.department_id == payload.department_id,
            ServiceRequestTypePermission.role == payload.role,
            ServiceRequestTypePermission.action == payload.action,
        )
    )

    if item is None:
        item = ServiceRequestTypePermission(
            hospital_id=hospital_id,
            request_type_id=request_type_id,
            department_id=payload.department_id,
            role=payload.role,
            action=payload.action,
            is_allowed=payload.is_allowed,
        )
        db.add(item)
        audit_action = "service_request_permission.create"
    else:
        item.is_allowed = payload.is_allowed
        audit_action = "service_request_permission.update"

    try:
        db.flush()

        write_audit(
            db,
            actor_user_id=user.id,
            hospital_id=hospital_id,
            action=audit_action,
            resource_type="service_request_type_permission",
            resource_id=item.id,
        )

        db.commit()
        db.refresh(item)

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="The permission conflicts with an existing configuration.",
        )

    return build_permission_response(item)


@router.get(
    "/request-types/{request_type_id}/permissions",
    response_model=list[ServiceRequestPermissionResponse],
)
def list_service_request_permissions(
    hospital_id: int,
    request_type_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_membership(db, user, hospital_id)

    get_request_type(
        db,
        hospital_id,
        request_type_id,
        active_only=False,
    )

    items = db.scalars(
        select(ServiceRequestTypePermission)
        .where(
            ServiceRequestTypePermission.hospital_id == hospital_id,
            ServiceRequestTypePermission.request_type_id == request_type_id,
        )
        .order_by(
            ServiceRequestTypePermission.department_id,
            ServiceRequestTypePermission.role,
            ServiceRequestTypePermission.action,
        )
    ).all()

    return [build_permission_response(item) for item in items]
