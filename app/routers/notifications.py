from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    Hospital,
    HospitalMembership,
    Notification,
    User,
)
from app.permissions import write_audit
from app.routers.auth import get_current_user
from app.schemas import NotificationView


router = APIRouter(
    prefix="/api/notifications",
    tags=["notifications"],
)


def _visible_notifications_query(user: User):
    query = select(Notification).where(
        Notification.recipient_user_id == user.id
    )

    if user.role == "patient":
        # Patient notifications are private to that patient.
        return query

    if user.role == "hospital_staff":
        active_hospital_ids = (
            select(HospitalMembership.hospital_id)
            .join(
                Hospital,
                Hospital.id == HospitalMembership.hospital_id,
            )
            .where(
                HospitalMembership.user_id == user.id,
                HospitalMembership.is_active.is_(True),
                Hospital.is_active.is_(True),
            )
        )

        return query.where(
            or_(
                Notification.hospital_id.is_(None),
                Notification.hospital_id.in_(active_hospital_ids),
            )
        )

    # Unknown account roles receive no notifications.
    return query.where(Notification.id == -1)


def _view(item: Notification) -> NotificationView:
    return NotificationView(
        id=item.id,
        hospital_id=item.hospital_id,
        event_type=item.event_type,
        title=item.title,
        message=item.message,
        resource_type=item.resource_type,
        resource_id=item.resource_id,
        is_read=item.is_read,
        created_at=item.created_at.isoformat() + "Z",
    )


@router.get("/me", response_model=list[NotificationView])
def my_notifications(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = db.scalars(
        _visible_notifications_query(user)
        .order_by(Notification.created_at.desc())
        .limit(100)
    ).all()

    return [_view(item) for item in rows]


@router.patch("/{notification_id}/read")
def mark_notification_read(
    notification_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    item = db.scalar(
        _visible_notifications_query(user).where(
            Notification.id == notification_id
        )
    )

    if item is None:
        raise HTTPException(
            status_code=404,
            detail="Notification not found.",
        )

    result = db.execute(
        update(Notification)
        .where(
            Notification.id == notification_id,
            Notification.recipient_user_id == user.id,
            Notification.is_read.is_(False),
        )
        .values(is_read=True)
        .execution_options(synchronize_session=False)
    )

    if result.rowcount == 1:
        write_audit(
            db,
            actor_user_id=user.id,
            hospital_id=item.hospital_id,
            action="notification.mark_read",
            resource_type="notification",
            resource_id=item.id,
        )

        db.commit()

    return {"message": "Notification marked as read."}


@router.patch("/read-all")
def mark_all_notifications_read(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    result = db.execute(
        update(Notification)
        .where(
            Notification.id.in_(
                _visible_notifications_query(user)
                .with_only_columns(Notification.id)
            ),
            Notification.is_read.is_(False),
        )
        .values(is_read=True)
        .execution_options(synchronize_session=False)
    )

    if result.rowcount:
        write_audit(
            db,
            actor_user_id=user.id,
            hospital_id=None,
            action="notification.mark_all_read",
            resource_type="notification",
            resource_id=None,
        )

        db.commit()

    return {
        "message": "Notifications marked as read.",
        "updated": result.rowcount,
    }