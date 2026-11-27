
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    Department,
    HospitalMembership,
    StaffDepartmentAssignment,
    User,
)
from app.permissions import (
    require_hospital_membership,
    write_audit,
)
from app.routers.auth import get_current_user
from app.schemas import (
    DepartmentCreateRequest,
    DepartmentResponse,
    DepartmentAssignmentCreateRequest,
    DepartmentAssignmentResponse,
)


router = APIRouter(
    prefix="/api/hospitals/{hospital_id}/departments",
    tags=["departments"],
)



DEPARTMENT_ROLES = {
    "department_lead",
    "clinician",
    "nurse",
    "technician",
    "pharmacist",
    "administrative_staff",
    "medical_records_officer",
    "laboratory_technician",
    "radiologist",
    "blood_bank_technician",
    "physiotherapist",
    "surgeon",
    "emergency_clinician",
    "finance_officer",
    "accountant",
    "cashier",
}



def require_department_admin(
    db: Session,
    user: User,
    hospital_id: int,
):
    return require_hospital_membership(
        db,
        user,
        hospital_id,
        allowed_roles={"hospital_admin"},
    )


def get_department(
    db: Session,
    hospital_id: int,
    department_id: int,
    *,
    active_only: bool = True,
) -> Department:
    query = select(Department).where(
        Department.id == department_id,
        Department.hospital_id == hospital_id,
    )

    if active_only:
        query = query.where(Department.is_active.is_(True))

    department = db.scalar(query)

    if department is None:
        raise HTTPException(
            status_code=404,
            detail="Department not found.",
        )

    return department


@router.post(
    "",
    response_model=DepartmentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_department(
    hospital_id: int,
    payload: DepartmentCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_department_admin(db, user, hospital_id)

    name = " ".join(payload.name.split())

    department = Department(
        hospital_id=hospital_id,
        name=name,
        description=payload.description.strip(),
        is_active=True,
    )

    db.add(department)

    try:
        db.flush()

        write_audit(
            db,
            actor_user_id=user.id,
            hospital_id=hospital_id,
            action="department.create",
            resource_type="department",
            resource_id=department.id,
        )

        db.commit()
        db.refresh(department)

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="A department with this name already exists.",
        )

    return DepartmentResponse(
        id=department.id,
        hospital_id=department.hospital_id,
        name=department.name,
        description=department.description,
        is_active=department.is_active,
    )


@router.get(
    "",
    response_model=list[DepartmentResponse],
)
def list_departments(
    hospital_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_hospital_membership(
        db,
        user,
        hospital_id,
    )

    departments = db.scalars(
        select(Department)
        .where(
            Department.hospital_id == hospital_id,
            Department.is_active.is_(True),
        )
        .order_by(Department.name)
    ).all()

    return [
        DepartmentResponse(
            id=item.id,
            hospital_id=item.hospital_id,
            name=item.name,
            description=item.description,
            is_active=item.is_active,
        )
        for item in departments
    ]


@router.patch(
    "/{department_id}",
    response_model=DepartmentResponse,
)
def deactivate_department(
    hospital_id: int,
    department_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_department_admin(db, user, hospital_id)

    department = get_department(
        db,
        hospital_id,
        department_id,
    )

    department.is_active = False

    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=hospital_id,
        action="department.deactivate",
        resource_type="department",
        resource_id=department.id,
    )

    db.commit()
    db.refresh(department)

    return DepartmentResponse(
        id=department.id,
        hospital_id=department.hospital_id,
        name=department.name,
        description=department.description,
        is_active=department.is_active,
    )


@router.post(
    "/{department_id}/assignments",
    response_model=DepartmentAssignmentResponse,
    status_code=status.HTTP_201_CREATED,
)
def assign_staff_to_department(
    hospital_id: int,
    department_id: int,
    payload: DepartmentAssignmentCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_department_admin(db, user, hospital_id)

    department = get_department(
        db,
        hospital_id,
        department_id,
    )

    email = str(payload.email).strip().lower()

    target = db.scalar(
        select(User).where(
            User.email == email,
            User.role == "hospital_staff",
            User.is_active.is_(True),
            User.email_verified.is_(True),
        )
    )

    if target is None:
        raise HTTPException(
            status_code=404,
            detail="Verified hospital staff account not found.",
        )

    membership = db.scalar(
        select(HospitalMembership).where(
            HospitalMembership.user_id == target.id,
            HospitalMembership.hospital_id == hospital_id,
            HospitalMembership.is_active.is_(True),
        )
    )

    if membership is None:
        raise HTTPException(
            status_code=403,
            detail="Staff member has no active membership in this hospital.",
        )

    existing = db.scalar(
        select(StaffDepartmentAssignment).where(
            StaffDepartmentAssignment.user_id == target.id,
            StaffDepartmentAssignment.department_id == department.id,
        )
    )

    if existing is not None and existing.is_active:
        raise HTTPException(
            status_code=409,
            detail="Staff member is already assigned to this department.",
        )

    if existing is None:
        assignment = StaffDepartmentAssignment(
            user_id=target.id,
            department_id=department.id,
            role=payload.role,
            is_active=True,
        )
        db.add(assignment)
    else:
        assignment = existing
        assignment.role = payload.role
        assignment.is_active = True

    try:
        db.flush()

        write_audit(
            db,
            actor_user_id=user.id,
            hospital_id=hospital_id,
            action="department.staff.assign",
            resource_type="staff_department_assignment",
            resource_id=assignment.id,
        )

        db.commit()
        db.refresh(assignment)

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Department assignment conflicts with an existing record.",
        )

    return DepartmentAssignmentResponse(
        id=assignment.id,
        department_id=department.id,
        user_id=target.id,
        staff_name=target.name,
        staff_email=target.email,
        role=assignment.role,
        is_active=assignment.is_active,
    )


@router.get(
    "/{department_id}/assignments",
    response_model=list[DepartmentAssignmentResponse],
)
def list_department_assignments(
    hospital_id: int,
    department_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_department_admin(db, user, hospital_id)

    department = get_department(
        db,
        hospital_id,
        department_id,
    )

    rows = db.execute(
        select(StaffDepartmentAssignment, User)
        .join(
            User,
            User.id == StaffDepartmentAssignment.user_id,
        )
        .where(
            StaffDepartmentAssignment.department_id == department.id,
            StaffDepartmentAssignment.is_active.is_(True),
        )
        .order_by(User.name)
    ).all()

    results = []

    for assignment, staff in rows:
        membership = db.scalar(
            select(HospitalMembership).where(
                HospitalMembership.user_id == staff.id,
                HospitalMembership.hospital_id == hospital_id,
                HospitalMembership.is_active.is_(True),
            )
        )

        if membership is None:
            continue

        results.append(
            DepartmentAssignmentResponse(
                id=assignment.id,
                department_id=department.id,
                user_id=staff.id,
                staff_name=staff.name,
                staff_email=staff.email,
                role=assignment.role,
                is_active=assignment.is_active,
            )
        )

    return results


@router.delete(
    "/{department_id}/assignments/{assignment_id}",
)
def revoke_department_assignment(
    hospital_id: int,
    department_id: int,
    assignment_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_department_admin(db, user, hospital_id)

    department = get_department(
        db,
        hospital_id,
        department_id,
    )

    assignment = db.scalar(
        select(StaffDepartmentAssignment).where(
            StaffDepartmentAssignment.id == assignment_id,
            StaffDepartmentAssignment.department_id == department.id,
            StaffDepartmentAssignment.is_active.is_(True),
        )
    )

    if assignment is None:
        raise HTTPException(
            status_code=404,
            detail="Active department assignment not found.",
        )

    assignment.is_active = False

    write_audit(
        db,
        actor_user_id=user.id,
        hospital_id=hospital_id,
        action="department.staff.revoke",
        resource_type="staff_department_assignment",
        resource_id=assignment.id,
    )

    db.commit()

    return {
        "message": "Department assignment revoked.",
        "assignment_id": assignment.id,
    }
