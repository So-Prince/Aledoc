
import os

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
    Hospital,
    HospitalMembership,
    Department,
    StaffDepartmentAssignment,
    User,
    SessionToken,
)
from app.security import (
    hash_password,
    create_session_token,
    hash_session_token,
    session_expiry,
)


client = TestClient(app)



def make_user(db, email, role="hospital_staff"):
    import uuid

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
    return membership


def setup_function():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def teardown_function():
    Base.metadata.drop_all(bind=engine)


def test_hospital_admin_can_create_and_list_departments():
    db = SessionLocal()

    admin, token = make_user(db, "deptadmin1@example.com")
    hospital = make_hospital(db, "Department Hospital")
    make_membership(db, admin, hospital, "hospital_admin")

    hospital_id = hospital.id
    db.commit()
    db.close()

    headers = {"Authorization": f"Bearer {token}"}

    created = client.post(
        f"/api/hospitals/{hospital_id}/departments",
        headers=headers,
        json={
            "name": "  Emergency   Department ",
            "description": "Emergency care unit.",
        },
    )

    assert created.status_code == 201
    assert created.json()["name"] == "Emergency Department"
    assert created.json()["is_active"] is True

    listed = client.get(
        f"/api/hospitals/{hospital_id}/departments",
        headers=headers,
    )

    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert listed.json()[0]["name"] == "Emergency Department"


def test_duplicate_department_name_is_rejected():
    db = SessionLocal()

    admin, token = make_user(db, "deptadmin2@example.com")
    hospital = make_hospital(db, "Duplicate Test Hospital")
    make_membership(db, admin, hospital, "hospital_admin")

    hospital_id = hospital.id
    db.commit()
    db.close()

    headers = {"Authorization": f"Bearer {token}"}
    payload = {"name": "Laboratory", "description": "Lab unit"}

    first = client.post(
        f"/api/hospitals/{hospital_id}/departments",
        headers=headers,
        json=payload,
    )

    second = client.post(
        f"/api/hospitals/{hospital_id}/departments",
        headers=headers,
        json=payload,
    )

    assert first.status_code == 201
    assert second.status_code == 409


def test_same_department_name_allowed_in_different_hospitals():
    db = SessionLocal()

    admin_a, token_a = make_user(db, "deptadmin3a@example.com")
    admin_b, token_b = make_user(db, "deptadmin3b@example.com")

    hospital_a = make_hospital(db, "Hospital A")
    hospital_b = make_hospital(db, "Hospital B")

    make_membership(db, admin_a, hospital_a, "hospital_admin")
    make_membership(db, admin_b, hospital_b, "hospital_admin")

    id_a = hospital_a.id
    id_b = hospital_b.id

    db.commit()
    db.close()

    response_a = client.post(
        f"/api/hospitals/{id_a}/departments",
        headers={"Authorization": f"Bearer {token_a}"},
        json={"name": "Radiology"},
    )

    response_b = client.post(
        f"/api/hospitals/{id_b}/departments",
        headers={"Authorization": f"Bearer {token_b}"},
        json={"name": "Radiology"},
    )

    assert response_a.status_code == 201
    assert response_b.status_code == 201


def test_non_admin_cannot_create_department():
    db = SessionLocal()

    doctor, token = make_user(db, "deptdoctor1@example.com")
    hospital = make_hospital(db, "Doctor Test Hospital")
    make_membership(db, doctor, hospital, "doctor")

    hospital_id = hospital.id
    db.commit()
    db.close()

    response = client.post(
        f"/api/hospitals/{hospital_id}/departments",
        headers={"Authorization": f"Bearer {token}"},
        json={"name": "Cardiology"},
    )

    assert response.status_code == 403


def test_staff_without_membership_cannot_be_assigned():
    db = SessionLocal()

    admin, admin_token = make_user(db, "assignadmin1@example.com")
    staff, _ = make_user(db, "outsidestaff1@example.com")

    hospital = make_hospital(db, "Assignment Hospital")
    make_membership(db, admin, hospital, "hospital_admin")

    department = Department(
        hospital_id=hospital.id,
        name="Laboratory",
        description="",
        is_active=True,
    )
    db.add(department)
    db.flush()

    hospital_id = hospital.id
    department_id = department.id
    staff_email = staff.email

    db.commit()
    db.close()

    response = client.post(
        f"/api/hospitals/{hospital_id}/departments/"
        f"{department_id}/assignments",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={
            "email": staff_email,
            "role": "technician",
        },
    )

    assert response.status_code == 403


def test_staff_can_belong_to_multiple_departments():
    db = SessionLocal()

    admin, admin_token = make_user(db, "multideptadmin@example.com")
    staff, _ = make_user(db, "multideptstaff@example.com")

    hospital = make_hospital(db, "Multi Department Hospital")
    make_membership(db, admin, hospital, "hospital_admin")
    make_membership(db, staff, hospital, "staff")

    department_a = Department(
        hospital_id=hospital.id,
        name="Laboratory",
        description="",
        is_active=True,
    )
    department_b = Department(
        hospital_id=hospital.id,
        name="Emergency",
        description="",
        is_active=True,
    )

    db.add_all([department_a, department_b])
    db.flush()

    hospital_id = hospital.id
    department_a_id = department_a.id
    department_b_id = department_b.id
    staff_email = staff.email

    db.commit()
    db.close()

    headers = {"Authorization": f"Bearer {admin_token}"}

    first = client.post(
        f"/api/hospitals/{hospital_id}/departments/"
        f"{department_a_id}/assignments",
        headers=headers,
        json={"email": staff_email, "role": "technician"},
    )

    second = client.post(
        f"/api/hospitals/{hospital_id}/departments/"
        f"{department_b_id}/assignments",
        headers=headers,
        json={"email": staff_email, "role": "nurse"},
    )

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["user_id"] == second.json()["user_id"]


def test_duplicate_active_assignment_is_rejected():
    db = SessionLocal()

    admin, admin_token = make_user(db, "duplicateassignadmin@example.com")
    staff, _ = make_user(db, "duplicateassignstaff@example.com")

    hospital = make_hospital(db, "Duplicate Assignment Hospital")
    make_membership(db, admin, hospital, "hospital_admin")
    make_membership(db, staff, hospital, "staff")

    department = Department(
        hospital_id=hospital.id,
        name="Pharmacy",
        description="",
        is_active=True,
    )
    db.add(department)
    db.flush()

    hospital_id = hospital.id
    department_id = department.id
    staff_email = staff.email

    db.commit()
    db.close()

    url = (
        f"/api/hospitals/{hospital_id}/departments/"
        f"{department_id}/assignments"
    )
    headers = {"Authorization": f"Bearer {admin_token}"}
    payload = {"email": staff_email, "role": "pharmacist"}

    first = client.post(url, headers=headers, json=payload)
    second = client.post(url, headers=headers, json=payload)

    assert first.status_code == 201
    assert second.status_code == 409


def test_patient_account_cannot_be_assigned_to_department():
    db = SessionLocal()

    admin, admin_token = make_user(db, "patientassignadmin@example.com")
    patient, _ = make_user(
        db,
        "departmentpatient@example.com",
        role="patient",
    )

    hospital = make_hospital(db, "Patient Assignment Hospital")
    make_membership(db, admin, hospital, "hospital_admin")

    department = Department(
        hospital_id=hospital.id,
        name="Outpatient",
        description="",
        is_active=True,
    )
    db.add(department)
    db.flush()

    hospital_id = hospital.id
    department_id = department.id
    patient_email = patient.email

    db.commit()
    db.close()

    response = client.post(
        f"/api/hospitals/{hospital_id}/departments/"
        f"{department_id}/assignments",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"email": patient_email, "role": "clinician"},
    )

    assert response.status_code == 404


def test_hospital_cannot_access_another_hospitals_department():
    db = SessionLocal()

    admin_a, token_a = make_user(db, "tenantadmina@example.com")
    admin_b, token_b = make_user(db, "tenantadminb@example.com")

    hospital_a = make_hospital(db, "Tenant Hospital A")
    hospital_b = make_hospital(db, "Tenant Hospital B")

    make_membership(db, admin_a, hospital_a, "hospital_admin")
    make_membership(db, admin_b, hospital_b, "hospital_admin")

    department = Department(
        hospital_id=hospital_a.id,
        name="Private Department",
        description="",
        is_active=True,
    )
    db.add(department)
    db.flush()

    hospital_a_id = hospital_a.id
    hospital_b_id = hospital_b.id
    department_id = department.id

    db.commit()
    db.close()

    response = client.patch(
        f"/api/hospitals/{hospital_b_id}/departments/{department_id}",
        headers={"Authorization": f"Bearer {token_b}"},
    )

    assert response.status_code == 404


def test_inactive_hospital_membership_cannot_manage_departments():
    db = SessionLocal()

    admin, token = make_user(db, "inactiveadmin@example.com")
    hospital = make_hospital(db, "Inactive Membership Hospital")

    membership = make_membership(
        db,
        admin,
        hospital,
        "hospital_admin",
    )
    membership.is_active = False

    hospital_id = hospital.id
    db.commit()
    db.close()

    response = client.get(
        f"/api/hospitals/{hospital_id}/departments",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 404


def test_department_assignment_can_be_revoked():
    db = SessionLocal()

    admin, admin_token = make_user(db, "revokeadmin@example.com")
    staff, _ = make_user(db, "revokestaff@example.com")

    hospital = make_hospital(db, "Revocation Hospital")
    make_membership(db, admin, hospital, "hospital_admin")
    make_membership(db, staff, hospital, "staff")

    department = Department(
        hospital_id=hospital.id,
        name="Diagnostics",
        description="",
        is_active=True,
    )
    db.add(department)
    db.flush()

    hospital_id = hospital.id
    department_id = department.id
    staff_email = staff.email

    db.commit()
    db.close()

    headers = {"Authorization": f"Bearer {admin_token}"}

    assigned = client.post(
        f"/api/hospitals/{hospital_id}/departments/"
        f"{department_id}/assignments",
        headers=headers,
        json={"email": staff_email, "role": "technician"},
    )

    assert assigned.status_code == 201
    assignment_id = assigned.json()["id"]

    revoked = client.delete(
        f"/api/hospitals/{hospital_id}/departments/"
        f"{department_id}/assignments/{assignment_id}",
        headers=headers,
    )

    assert revoked.status_code == 200

    db = SessionLocal()
    stored = db.get(StaffDepartmentAssignment, assignment_id)
    db.close()

    assert stored is not None
    assert stored.is_active is False


def test_revoked_assignment_can_be_reactivated():
    db = SessionLocal()

    admin, admin_token = make_user(db, "reactivateadmin@example.com")
    staff, _ = make_user(db, "reactivatestaff@example.com")

    hospital = make_hospital(db, "Reactivation Hospital")
    make_membership(db, admin, hospital, "hospital_admin")
    make_membership(db, staff, hospital, "staff")

    department = Department(
        hospital_id=hospital.id,
        name="Radiology",
        description="",
        is_active=True,
    )
    db.add(department)
    db.flush()

    assignment = StaffDepartmentAssignment(
        user_id=staff.id,
        department_id=department.id,
        role="technician",
        is_active=False,
    )
    db.add(assignment)

    hospital_id = hospital.id
    department_id = department.id
    staff_email = staff.email

    db.commit()
    db.close()

    response = client.post(
        f"/api/hospitals/{hospital_id}/departments/"
        f"{department_id}/assignments",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"email": staff_email, "role": "clinician"},
    )

    assert response.status_code == 201
    assert response.json()["is_active"] is True
    assert response.json()["role"] == "clinician"
