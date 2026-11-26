from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Hospital,
    HospitalMembership,
    Notification,
    User,
)


HOSPITAL_PERMISSIONS = {
    "hospital_admin": {
        "view_patients",
        "link_patients",
        "create_referrals",
        "view_referrals",
        "respond_referrals",
        "manage_members",
    },
    "doctor": {
        "view_patients",
        "link_patients",
        "create_referrals",
        "view_referrals",
        "respond_referrals",
    },
    "referral_coordinator": {
        "view_patients",
        "link_patients",
        "create_referrals",
        "view_referrals",
        "respond_referrals",
    },
    # Generic staff receive no patient or referral permissions by default.
    "staff": set(),
}

HOSPITAL_ROLES = set(HOSPITAL_PERMISSIONS)

# Referral notifications go only to roles permitted to view referrals.
HOSPITAL_NOTIFICATION_ROLES = {
    role
    for role, permissions in HOSPITAL_PERMISSIONS.items()
    if "view_referrals" in permissions
}


def require_hospital_membership(
    db: Session,
    user: User,
    hospital_id: int,
    allowed_roles: set[str] | None = None,
) -> HospitalMembership:
    hospital = db.scalar(
        select(Hospital).where(
            Hospital.id == hospital_id,
            Hospital.is_active.is_(True),
        )
    )

    if hospital is None:
        raise HTTPException(status_code=404, detail="Hospital not found.")

    if (
        user.role != "hospital_staff"
        or not user.is_active
        or not user.email_verified
    ):
        raise HTTPException(status_code=404, detail="Hospital not found.")

    membership = db.scalar(
        select(HospitalMembership).where(
            HospitalMembership.user_id == user.id,
            HospitalMembership.hospital_id == hospital_id,
            HospitalMembership.is_active.is_(True),
        )
    )

    if membership is None or membership.role not in HOSPITAL_ROLES:
        raise HTTPException(status_code=404, detail="Hospital not found.")

    if allowed_roles is not None and membership.role not in allowed_roles:
        raise HTTPException(
            status_code=403,
            detail="Your hospital role cannot perform this action.",
        )

    return membership


def require_hospital_permission(
    db: Session,
    user: User,
    hospital_id: int,
    permission: str,
) -> HospitalMembership:
    allowed_roles = {
        role
        for role, permissions in HOSPITAL_PERMISSIONS.items()
        if permission in permissions
    }

    if not allowed_roles:
        raise ValueError(f"Unknown hospital permission: {permission}")

    return require_hospital_membership(
        db,
        user,
        hospital_id,
        allowed_roles,
    )


def write_audit(
    db: Session,
    *,
    actor_user_id: int | None,
    hospital_id: int | None,
    action: str,
    resource_type: str,
    resource_id: int | str | None,
    outcome: str = "success",
) -> None:
    from app.models import AuditLog

    db.add(
        AuditLog(
            actor_user_id=actor_user_id,
            hospital_id=hospital_id,
            action=action,
            resource_type=resource_type,
            resource_id=(
                str(resource_id)
                if resource_id is not None
                else None
            ),
            outcome=outcome,
        )
    )


def notify_hospital_members(
    db: Session,
    *,
    hospital_id: int,
    event_type: str,
    title: str,
    message: str,
    resource_type: str,
    resource_id: int,
) -> None:
    memberships = db.execute(
        select(HospitalMembership, User)
        .join(User, User.id == HospitalMembership.user_id)
        .join(Hospital, Hospital.id == HospitalMembership.hospital_id)
        .where(
            HospitalMembership.hospital_id == hospital_id,
            HospitalMembership.role.in_(HOSPITAL_NOTIFICATION_ROLES),
            HospitalMembership.is_active.is_(True),
            Hospital.is_active.is_(True),
            User.role == "hospital_staff",
            User.is_active.is_(True),
            User.email_verified.is_(True),
        )
    ).all()

    for membership, user in memberships:
        db.add(
            Notification(
                recipient_user_id=user.id,
                hospital_id=hospital_id,
                event_type=event_type,
                title=title,
                message=message,
                resource_type=resource_type,
                resource_id=resource_id,
            )
        )