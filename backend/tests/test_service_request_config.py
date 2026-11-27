
import os
import uuid

os.environ["APP_ENV"] = "test"
os.environ["SECRET_KEY"] = (
    "test-only-secret-key-do-not-use-in-production-123456789"
)
os.environ["DATABASE_URL"] = "sqlite:///./aledoc_stage2_test.db"
os.environ["EMAIL_BACKEND"] = "console"

from fastapi.testclient import TestClient

from app.database import Base, engine, SessionLocal
from app.main import app
from app.models import (
    Department,
    Hospital,
    HospitalMembership,
    SessionToken,
    User,
)
from app.security import (
    create_session_token,
    hash_password,
    hash_session_token,
    session_expiry,
)


client = TestClient(app)


def make_user(db, role="hospital_staff"):
    unique = uuid.uuid4().hex[:12]

    user = User(
        patient_uid="ALD-" + unique.upper(),
        name="Test " + unique,
        email=f"{unique}@example.com",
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


def make_hospital(db, name="Service Request Hospital"):
    hospital = Hospital(
        name=name,
        area="Ilorin",
        is_active=True,
    )
    db.add(hospital)
    db.flush()
    return hospital


def make_membership(db, user, hospital, role="hospital_admin"):
    membership = HospitalMembership(
        user_id=user.id,
        hospital_id=hospital.id,
        role=role,
        is_active=True,
    )
    db.add(membership)
    return membership


def make_department(db, hospital, name):
    department = Department(
        hospital_id=hospital.id,
        name=name,
        description="Test department",
        is_active=True,
    )
    db.add(department)
    db.flush()
    return department


def setup_function():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def teardown_function():
    Base.metadata.drop_all(bind=engine)


def create_test_environment():
    db = SessionLocal()

    admin, token = make_user(db)
    hospital = make_hospital(db)
    make_membership(db, admin, hospital)

    source = make_department(db, hospital, "Medical Records")
    destination = make_department(db, hospital, "Laboratory")

    result = {
        "token": token,
        "hospital_id": hospital.id,
        "source_id": source.id,
        "destination_id": destination.id,
    }

    db.commit()
    db.close()

    return result


def create_request_type(headers, hospital_id, code="LAB_REQUEST"):
    return client.post(
        f"/api/hospitals/{hospital_id}/service-request-config/request-types",
        headers=headers,
        json={
            "code": code,
            "name": "Laboratory Request",
            "description": "Request laboratory services",
            "requires_patient": True,
            "requires_encounter": True,
        },
    )


def test_admin_can_create_and_list_request_types():
    env = create_test_environment()
    headers = {"Authorization": f"Bearer {env['token']}"}

    created = create_request_type(headers, env["hospital_id"])

    assert created.status_code == 201
    assert created.json()["code"] == "LAB_REQUEST"
    assert created.json()["requires_patient"] is True
    assert created.json()["requires_encounter"] is True
    assert created.json()["is_active"] is True

    listed = client.get(
        f"/api/hospitals/{env['hospital_id']}/service-request-config/request-types",
        headers=headers,
    )

    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert listed.json()[0]["name"] == "Laboratory Request"


def test_duplicate_request_type_code_is_rejected():
    env = create_test_environment()
    headers = {"Authorization": f"Bearer {env['token']}"}

    first = create_request_type(headers, env["hospital_id"])
    second = create_request_type(headers, env["hospital_id"])

    assert first.status_code == 201
    assert second.status_code == 409


def test_encounter_requirement_needs_patient_requirement():
    env = create_test_environment()
    headers = {"Authorization": f"Bearer {env['token']}"}

    response = client.post(
        f"/api/hospitals/{env['hospital_id']}/service-request-config/request-types",
        headers=headers,
        json={
            "code": "ENCOUNTER_ONLY",
            "name": "Encounter Only Request",
            "requires_patient": False,
            "requires_encounter": True,
        },
    )

    assert response.status_code == 422


def test_non_admin_cannot_create_request_type():
    db = SessionLocal()

    doctor, token = make_user(db)
    hospital = make_hospital(db, "Non Admin Hospital")
    make_membership(db, doctor, hospital, role="doctor")

    hospital_id = hospital.id
    db.commit()
    db.close()

    response = create_request_type(
        {"Authorization": f"Bearer {token}"},
        hospital_id,
    )

    assert response.status_code == 403


def test_admin_can_create_and_list_department_route():
    env = create_test_environment()
    headers = {"Authorization": f"Bearer {env['token']}"}

    request_type = create_request_type(headers, env["hospital_id"])
    assert request_type.status_code == 201

    request_type_id = request_type.json()["id"]

    created = client.post(
        f"/api/hospitals/{env['hospital_id']}/service-request-config/"
        f"request-types/{request_type_id}/routes",
        headers=headers,
        json={
            "source_department_id": env["source_id"],
            "destination_department_id": env["destination_id"],
        },
    )

    assert created.status_code == 201
    assert created.json()["source_department_id"] == env["source_id"]
    assert created.json()["destination_department_id"] == env["destination_id"]

    listed = client.get(
        f"/api/hospitals/{env['hospital_id']}/service-request-config/"
        f"request-types/{request_type_id}/routes",
        headers=headers,
    )

    assert listed.status_code == 200
    assert len(listed.json()) == 1


def test_duplicate_route_is_rejected():
    env = create_test_environment()
    headers = {"Authorization": f"Bearer {env['token']}"}

    request_type = create_request_type(headers, env["hospital_id"])
    request_type_id = request_type.json()["id"]

    url = (
        f"/api/hospitals/{env['hospital_id']}/service-request-config/"
        f"request-types/{request_type_id}/routes"
    )
    payload = {
        "source_department_id": env["source_id"],
        "destination_department_id": env["destination_id"],
    }

    first = client.post(url, headers=headers, json=payload)
    second = client.post(url, headers=headers, json=payload)

    assert first.status_code == 201
    assert second.status_code == 409


def test_same_department_cannot_be_source_and_destination():
    env = create_test_environment()
    headers = {"Authorization": f"Bearer {env['token']}"}

    request_type = create_request_type(headers, env["hospital_id"])
    request_type_id = request_type.json()["id"]

    response = client.post(
        f"/api/hospitals/{env['hospital_id']}/service-request-config/"
        f"request-types/{request_type_id}/routes",
        headers=headers,
        json={
            "source_department_id": env["source_id"],
            "destination_department_id": env["source_id"],
        },
    )

    assert response.status_code == 422


def test_permission_requires_department_to_participate_in_active_route():
    env = create_test_environment()
    headers = {"Authorization": f"Bearer {env['token']}"}

    request_type = create_request_type(headers, env["hospital_id"])
    request_type_id = request_type.json()["id"]

    response = client.post(
        f"/api/hospitals/{env['hospital_id']}/service-request-config/"
        f"request-types/{request_type_id}/permissions",
        headers=headers,
        json={
            "department_id": env["source_id"],
            "role": "clinician",
            "action": "create",
            "is_allowed": True,
        },
    )

    assert response.status_code == 409


def test_admin_can_create_and_update_role_permission():
    env = create_test_environment()
    headers = {"Authorization": f"Bearer {env['token']}"}

    request_type = create_request_type(headers, env["hospital_id"])
    request_type_id = request_type.json()["id"]

    route = client.post(
        f"/api/hospitals/{env['hospital_id']}/service-request-config/"
        f"request-types/{request_type_id}/routes",
        headers=headers,
        json={
            "source_department_id": env["source_id"],
            "destination_department_id": env["destination_id"],
        },
    )

    assert route.status_code == 201

    url = (
        f"/api/hospitals/{env['hospital_id']}/service-request-config/"
        f"request-types/{request_type_id}/permissions"
    )
    payload = {
        "department_id": env["source_id"],
        "role": "clinician",
        "action": "create",
        "is_allowed": True,
    }

    created = client.post(url, headers=headers, json=payload)

    assert created.status_code == 200
    assert created.json()["is_allowed"] is True

    payload["is_allowed"] = False
    updated = client.post(url, headers=headers, json=payload)

    assert updated.status_code == 200
    assert updated.json()["is_allowed"] is False

    listed = client.get(url, headers=headers)

    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert listed.json()[0]["is_allowed"] is False


def test_route_cannot_use_department_from_another_hospital():
    db = SessionLocal()

    admin, token = make_user(db)
    hospital_a = make_hospital(db, "Hospital A")
    hospital_b = make_hospital(db, "Hospital B")

    make_membership(db, admin, hospital_a)

    source = make_department(db, hospital_a, "Records")
    foreign_department = make_department(db, hospital_b, "Laboratory")

    hospital_id = hospital_a.id
    source_id = source.id
    foreign_department_id = foreign_department.id

    db.commit()
    db.close()

    headers = {"Authorization": f"Bearer {token}"}

    request_type = create_request_type(headers, hospital_id)
    request_type_id = request_type.json()["id"]

    response = client.post(
        f"/api/hospitals/{hospital_id}/service-request-config/"
        f"request-types/{request_type_id}/routes",
        headers=headers,
        json={
            "source_department_id": source_id,
            "destination_department_id": foreign_department_id,
        },
    )

    assert response.status_code == 404


def test_admin_can_deactivate_request_type():
    env = create_test_environment()
    headers = {"Authorization": f"Bearer {env['token']}"}

    request_type = create_request_type(headers, env["hospital_id"])
    request_type_id = request_type.json()["id"]

    response = client.patch(
        f"/api/hospitals/{env['hospital_id']}/service-request-config/"
        f"request-types/{request_type_id}/deactivate",
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["is_active"] is False
