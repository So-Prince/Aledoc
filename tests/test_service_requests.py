
import os
import uuid

os.environ["APP_ENV"] = "test"
os.environ["SECRET_KEY"] = (
    "test-only-secret-key-do-not-use-in-production-123456789"
)
os.environ["DATABASE_URL"] = "sqlite:///./aledoc_stage2_test.db"
os.environ["EMAIL_BACKEND"] = "console"

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database import Base, engine, SessionLocal
from app.main import app
from app.models import (
    User,
    Hospital,
    HospitalMembership,
    Department,
    StaffDepartmentAssignment,
    SessionToken,
    ServiceRequest,
    ServiceRequestEvent,
    Notification,
)
from app.security import (
    hash_password,
    create_session_token,
    hash_session_token,
    session_expiry,
)


client = TestClient(app)


def make_user(db, email, role="hospital_staff"):
    user = User(
        patient_uid="ALD-" + uuid.uuid4().hex[:12].upper(),
        name=email.split("@")[0].title(),
        email=email,
        password_hash=hash_password("test-password-12345"),
        role=role,
        email_verified=True,
        is_active=True,
    )

    db.add(user)
    db.flush()

    token = create_session_token()

    db.add(
        SessionToken(
            user_id=user.id,
            token_hash=hash_session_token(token),
            expires_at=session_expiry(),
        )
    )

    return user, token


def make_hospital(db, name):
    hospital = Hospital(
        name=name,
        area="Ilorin",
        is_active=True,
    )
    db.add(hospital)
    db.flush()
    return hospital


def make_membership(db, user, hospital, role):
    membership = HospitalMembership(
        user_id=user.id,
        hospital_id=hospital.id,
        role=role,
        is_active=True,
    )
    db.add(membership)
    db.flush()
    return membership


def setup_function():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def teardown_function():
    Base.metadata.drop_all(bind=engine)


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def create_environment(
    source_create_allowed=True,
    destination_actions=None,
):
    if destination_actions is None:
        destination_actions = [
            "acknowledge",
            "process",
            "respond",
            "complete",
            "reject",
        ]

    db = SessionLocal()

    try:
        admin, admin_token = make_user(
            db, "serviceadmin@example.com"
        )
        sender, sender_token = make_user(
            db, "sender@example.com"
        )
        receiver, receiver_token = make_user(
            db, "receiver@example.com"
        )

        hospital = make_hospital(
            db, "Service Request Test Hospital"
        )

        make_membership(db, admin, hospital, "hospital_admin")
        make_membership(db, sender, hospital, "doctor")
        make_membership(db, receiver, hospital, "staff")

        db.commit()

        hospital_id = hospital.id
        sender_id = sender.id
        receiver_id = receiver.id

    finally:
        db.close()

    admin_headers = auth(admin_token)

    # Create source department.
    response = client.post(
        f"/api/hospitals/{hospital_id}/departments",
        headers=admin_headers,
        json={
            "name": "Medical Records",
            "description": "Medical records department",
        },
    )
    assert response.status_code == 201, response.text
    source_department_id = response.json()["id"]

    # Create destination department.
    response = client.post(
        f"/api/hospitals/{hospital_id}/departments",
        headers=admin_headers,
        json={
            "name": "Laboratory",
            "description": "Laboratory department",
        },
    )
    assert response.status_code == 201, response.text
    destination_department_id = response.json()["id"]

    # Assign sender to source department.
    response = client.post(
        (
            f"/api/hospitals/{hospital_id}/departments/"
            f"{source_department_id}/assignments"
        ),
        headers=admin_headers,
        json={
            "email": "sender@example.com",
            "role": "clinician",
        },
    )
    assert response.status_code == 201, response.text

    # Assign receiver to destination department.
    response = client.post(
        (
            f"/api/hospitals/{hospital_id}/departments/"
            f"{destination_department_id}/assignments"
        ),
        headers=admin_headers,
        json={
            "email": "receiver@example.com",
            "role": "technician",
        },
    )
    assert response.status_code == 201, response.text

    # Create a hospital-specific request type.
    response = client.post(
        (
            f"/api/hospitals/{hospital_id}/service-request-config/"
            "request-types"
        ),
        headers=admin_headers,
        json={
            "code": "DEPARTMENT_SUPPORT",
            "name": "Department Support Request",
            "description": "Operational interdepartmental request",
            "requires_patient": False,
            "requires_encounter": False,
        },
    )
    assert response.status_code == 201, response.text
    request_type_id = response.json()["id"]

    # Configure the source-to-destination route.
    response = client.post(
        (
            f"/api/hospitals/{hospital_id}/service-request-config/"
            f"request-types/{request_type_id}/routes"
        ),
        headers=admin_headers,
        json={
            "source_department_id": source_department_id,
            "destination_department_id": destination_department_id,
        },
    )
    assert response.status_code == 201, response.text
    route_id = response.json()["id"]

    # Configure source permission.
    response = client.post(
        (
            f"/api/hospitals/{hospital_id}/service-request-config/"
            f"request-types/{request_type_id}/permissions"
        ),
        headers=admin_headers,
        json={
            "department_id": source_department_id,
            "role": "clinician",
            "action": "create",
            "is_allowed": source_create_allowed,
        },
    )
    assert response.status_code == 200, response.text

    # Configure destination permissions.
    for action in destination_actions:
        response = client.post(
            (
                f"/api/hospitals/{hospital_id}/service-request-config/"
                f"request-types/{request_type_id}/permissions"
            ),
            headers=admin_headers,
            json={
                "department_id": destination_department_id,
                "role": "technician",
                "action": action,
                "is_allowed": True,
            },
        )
        assert response.status_code == 200, response.text

    return {
        "hospital_id": hospital_id,
        "source_department_id": source_department_id,
        "destination_department_id": destination_department_id,
        "request_type_id": request_type_id,
        "route_id": route_id,
        "sender_id": sender_id,
        "receiver_id": receiver_id,
        "sender_headers": auth(sender_token),
        "receiver_headers": auth(receiver_token),
        "admin_headers": admin_headers,
    }


def create_request(environment):
    response = client.post(
        (
            f"/api/hospitals/{environment['hospital_id']}"
            "/service-requests"
        ),
        headers=environment["sender_headers"],
        json={
            "route_id": environment["route_id"],
            "priority": "normal",
            "summary": "Request operational department support",
        },
    )

    return response


def transition_request(environment, request_id, action, headers=None):
    if headers is None:
        headers = environment["receiver_headers"]

    return client.post(
        (
            f"/api/hospitals/{environment['hospital_id']}"
            f"/service-requests/{request_id}/transition"
        ),
        headers=headers,
        json={
            "action": action,
            "note": f"Test action: {action}",
        },
    )


def test_complete_service_request_lifecycle_and_event_history():
    environment = create_environment()

    response = create_request(environment)

    assert response.status_code == 201, response.text

    request_id = response.json()["id"]
    assert response.json()["status"] == "created"

    # Destination acknowledges the request.
    response = transition_request(
        environment, request_id, "acknowledge"
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "acknowledged"

    # Destination begins processing.
    response = transition_request(
        environment, request_id, "process"
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "in_progress"

    # Destination submits a response.
    response = transition_request(
        environment, request_id, "respond"
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "responded"

    # Destination completes the request.
    response = transition_request(
        environment, request_id, "complete"
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "completed"

    db = SessionLocal()

    try:
        item = db.get(ServiceRequest, request_id)

        assert item.status == "completed"
        assert item.completed_at is not None

        events = db.scalars(
            select(ServiceRequestEvent)
            .where(
                ServiceRequestEvent.service_request_id == request_id
            )
            .order_by(ServiceRequestEvent.id)
        ).all()

        event_types = [event.event_type for event in events]

        assert event_types == [
            "created",
            "acknowledge",
            "process",
            "respond",
            "complete",
        ]

    finally:
        db.close()


def test_source_department_cannot_create_without_explicit_permission():
    environment = create_environment(
        source_create_allowed=False
    )

    response = create_request(environment)

    assert response.status_code == 403


def test_destination_cannot_view_request_without_permission():
    environment = create_environment(
        destination_actions=[]
    )

    response = create_request(environment)

    assert response.status_code == 201, response.text
    request_id = response.json()["id"]

    response = client.get(
        (
            f"/api/hospitals/{environment['hospital_id']}"
            f"/service-requests/{request_id}"
        ),
        headers=environment["receiver_headers"],
    )

    assert response.status_code == 404


def test_invalid_transition_is_rejected():
    environment = create_environment()

    response = create_request(environment)
    assert response.status_code == 201, response.text

    request_id = response.json()["id"]

    # A request cannot move directly from created to completed.
    response = transition_request(
        environment, request_id, "complete"
    )

    assert response.status_code == 409


def test_only_original_creator_can_cancel_request():
    environment = create_environment()

    response = create_request(environment)
    assert response.status_code == 201, response.text

    request_id = response.json()["id"]

    # Add another source-department user.
    db = SessionLocal()

    try:
        other_user, other_token = make_user(
            db, "another_sender@example.com"
        )

        make_membership(
            db,
            other_user,
            # Retrieve the existing hospital.
            db.get(
                Hospital,
                environment["hospital_id"],
            ),
            "doctor",
        )

        db.commit()
        other_user_id = other_user.id

    finally:
        db.close()

    # Assign the second user to the source department.
    response = client.post(
        (
            f"/api/hospitals/{environment['hospital_id']}/departments/"
            f"{environment['source_department_id']}/assignments"
        ),
        headers=environment["admin_headers"],
        json={
            "email": "another_sender@example.com",
            "role": "clinician",
        },
    )
    assert response.status_code == 201, response.text

    # Grant the source role permission to cancel.
    response = client.post(
        (
            f"/api/hospitals/{environment['hospital_id']}/"
            "service-request-config/"
            f"request-types/{environment['request_type_id']}/permissions"
        ),
        headers=environment["admin_headers"],
        json={
            "department_id": environment["source_department_id"],
            "role": "clinician",
            "action": "cancel",
            "is_allowed": True,
        },
    )
    assert response.status_code == 200, response.text

    # The other source user must not cancel someone else's request.
    response = transition_request(
        environment,
        request_id,
        "cancel",
        headers=auth(other_token),
    )

    assert response.status_code == 403

    # The original creator can cancel.
    response = transition_request(
        environment,
        request_id,
        "cancel",
        headers=environment["sender_headers"],
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "cancelled"


def test_request_is_not_accessible_under_another_hospital_id():
    environment = create_environment()

    response = create_request(environment)
    assert response.status_code == 201, response.text

    request_id = response.json()["id"]

    response = client.get(
        (
            f"/api/hospitals/{environment['hospital_id'] + 999}"
            f"/service-requests/{request_id}"
        ),
        headers=environment["receiver_headers"],
    )

    assert response.status_code == 404


def test_invalid_status_filter_is_rejected():
    environment = create_environment()

    response = client.get(
        (
            f"/api/hospitals/{environment['hospital_id']}"
            "/service-requests"
        ),
        headers=environment["sender_headers"],
        params={
            "department_id": environment["source_department_id"],
            "status_filter": "not_a_real_status",
        },
    )

    assert response.status_code == 422


def test_destination_transition_notifies_original_requester():
    environment = create_environment()

    response = create_request(environment)
    assert response.status_code == 201, response.text

    request_id = response.json()["id"]

    response = transition_request(
        environment, request_id, "acknowledge"
    )
    assert response.status_code == 200, response.text

    db = SessionLocal()

    try:
        notifications = db.scalars(
            select(Notification).where(
                Notification.recipient_user_id
                == environment["sender_id"],
                Notification.resource_type == "service_request",
                Notification.resource_id == request_id,
            )
        ).all()

        assert len(notifications) == 1
        assert notifications[0].event_type == "service_request.acknowledge"

    finally:
        db.close()
