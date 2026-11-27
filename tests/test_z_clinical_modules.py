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
    Department,
    EncounterCareTeam,
    Hospital,
    HospitalMembership,
    PatientEncounter,
    PatientHospitalLink,
    SessionToken,
    StaffDepartmentAssignment,
    User,
)
from app.routers.clinical_modules import MODULES, _validate_details
from fastapi import HTTPException

from app.security import (
    create_session_token,
    hash_password,
    hash_session_token,
    session_expiry,
)

client = TestClient(app)


def make_user(db, email, role="hospital_staff"):
    user = User(
        patient_uid="ALD-" + uuid.uuid4().hex[:12].upper(),
        name=email.split("@")[0],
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


def headers(token):
    return {"Authorization": f"Bearer {token}"}


def setup_function():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def teardown_function():
    Base.metadata.drop_all(bind=engine)


def make_environment():
    db = SessionLocal()
    hospital = Hospital(name="Clinical Module Hospital", area="Ilorin")
    db.add(hospital)
    db.flush()

    clinician, clinician_token = make_user(db, "clinician-module@example.com")
    lead, lead_token = make_user(db, "lead-module@example.com")
    receptionist, receptionist_token = make_user(
        db, "reception-module@example.com"
    )
    records_officer, records_token = make_user(
        db, "records-module@example.com"
    )
    patient, _ = make_user(db, "patient-module@example.com", role="patient")

    for user in (clinician, lead, receptionist, records_officer):
        db.add(
            HospitalMembership(
                user_id=user.id,
                hospital_id=hospital.id,
                role="staff",
                is_active=True,
            )
        )

    department = Department(
        hospital_id=hospital.id,
        name="Clinical Services",
        description="",
        is_active=True,
    )
    db.add(department)
    db.flush()

    for user, role in (
        (clinician, "clinician"),
        (lead, "department_lead"),
        (receptionist, "administrative_staff"),
        (records_officer, "medical_records_officer"),
    ):
        db.add(
            StaffDepartmentAssignment(
                user_id=user.id,
                department_id=department.id,
                role=role,
                is_active=True,
            )
        )

    link = PatientHospitalLink(
        patient_id=patient.id,
        hospital_id=hospital.id,
        local_patient_id="MOD-" + uuid.uuid4().hex[:8].upper(),
        status="active",
    )
    db.add(link)
    db.flush()

    encounter = PatientEncounter(
        patient_hospital_link_id=link.id,
        hospital_id=hospital.id,
        department_id=department.id,
        created_by_user_id=clinician.id,
        encounter_type="general",
        status="in_progress",
        administrative_note="",
    )
    db.add(encounter)
    db.flush()

    for user in (clinician, lead):
        db.add(
            EncounterCareTeam(
                encounter_id=encounter.id,
                user_id=user.id,
                assigned_by_user_id=clinician.id,
                responsibility="care_team_member",
                is_active=True,
            )
        )

    db.commit()
    result = {
        "hospital_id": hospital.id,
        "department_id": department.id,
        "patient_link_id": link.id,
        "encounter_id": encounter.id,
        "clinician_token": clinician_token,
        "lead_token": lead_token,
        "receptionist_token": receptionist_token,
        "records_token": records_token,
    }
    db.close()
    return result


def test_doctors_module_record_lifecycle_and_event_history():
    env = make_environment()
    url = (
        f"/api/hospitals/{env['hospital_id']}/clinical-modules/"
        "doctors/records"
    )
    response = client.post(
        url,
        headers=headers(env["clinician_token"]),
        json={
            "department_id": env["department_id"],
            "record_type": "assessment",
            "patient_hospital_link_id": env["patient_link_id"],
            "encounter_id": env["encounter_id"],
            "title": "Initial assessment",
            "details": {
                "assessment": "Clinician-entered assessment",
                "subjective": "Patient-reported symptoms",
                "objective": "Examination findings",
            },
        },
    )
    assert response.status_code == 201, response.text
    record = response.json()
    assert record["status"] == "draft"
    record_id = record["id"]

    submit = client.post(
        f"{url}/{record_id}/transitions",
        headers=headers(env["clinician_token"]),
        json={"action": "submit", "note": "Submitted for review"},
    )
    assert submit.status_code == 200, submit.text
    assert submit.json()["status"] == "submitted"

    self_verify = client.post(
        f"{url}/{record_id}/transitions",
        headers=headers(env["clinician_token"]),
        json={"action": "verify", "note": "Self-verification must fail"},
    )
    assert self_verify.status_code == 403, self_verify.text
    process = client.post(
        f"{url}/{record_id}/transitions",
        headers=headers(env["lead_token"]),
        json={"action": "process"},
    )
    assert process.status_code == 200, process.text
    verify = client.post(
        f"{url}/{record_id}/transitions",
        headers=headers(env["lead_token"]),
        json={"action": "verify", "note": "Reviewed by department lead"},
    )
    assert verify.status_code == 200, verify.text
    assert verify.json()["status"] == "verified"

    complete = client.post(
        f"{url}/{record_id}/transitions",
        headers=headers(env["lead_token"]),
        json={"action": "complete"},
    )
    assert complete.status_code == 200, complete.text
    assert complete.json()["status"] == "completed"

    events = client.get(
        f"{url}/{record_id}/events",
        headers=headers(env["lead_token"]),
    )
    assert events.status_code == 200, events.text
    assert [event["event_type"] for event in events.json()] == [
        "created", "submit", "process", "verify", "complete"
    ]


def test_module_rejects_user_without_module_role():
    env = make_environment()
    response = client.post(
        f"/api/hospitals/{env['hospital_id']}/clinical-modules/"
        "doctors/records",
        headers=headers(env["receptionist_token"]),
        json={
            "department_id": env["department_id"],
            "record_type": "assessment",
            "patient_hospital_link_id": env["patient_link_id"],
            "encounter_id": env["encounter_id"],
            "title": "Unauthorized assessment",
            "details": {"assessment": "Should not be saved"},
        },
    )
    assert response.status_code == 403


def test_module_rejects_missing_required_payload_fields():
    env = make_environment()
    response = client.post(
        f"/api/hospitals/{env['hospital_id']}/clinical-modules/"
        "doctors/records",
        headers=headers(env["clinician_token"]),
        json={
            "department_id": env["department_id"],
            "record_type": "diagnosis",
            "patient_hospital_link_id": env["patient_link_id"],
            "encounter_id": env["encounter_id"],
            "title": "Incomplete diagnosis",
            "details": {"notes": "No diagnosis field"},
        },
    )
    assert response.status_code == 422
    assert "diagnosis" in str(response.json())


def test_module_records_are_not_visible_across_hospitals():
    env = make_environment()
    url = (
        f"/api/hospitals/{env['hospital_id']}/clinical-modules/"
        "doctors/records"
    )
    created = client.post(
        url,
        headers=headers(env["clinician_token"]),
        json={
            "department_id": env["department_id"],
            "record_type": "assessment",
            "patient_hospital_link_id": env["patient_link_id"],
            "encounter_id": env["encounter_id"],
            "title": "Assessment",
            "details": {"assessment": "Private hospital record"},
        },
    )
    assert created.status_code == 201, created.text

    db = SessionLocal()
    other_hospital = Hospital(name="Other Hospital", area="Ilorin")
    db.add(other_hospital)
    db.commit()
    other_hospital_id = other_hospital.id
    db.close()

    response = client.get(
        f"/api/hospitals/{other_hospital_id}/clinical-modules/"
        f"doctors/records/{created.json()['id']}",
        headers=headers(env["clinician_token"]),
    )
    assert response.status_code == 404



def test_all_nine_modules_have_valid_record_type_catalogues():
    assert set(MODULES) == {
        "doctors",
        "nursing",
        "laboratory",
        "pharmacy",
        "radiology",
        "blood_bank",
        "physiotherapy",
        "theatre",
        "emergency",
    }

    for module_code, config in MODULES.items():
        assert config["roles"]
        assert config["types"]
        for record_type, required_fields in config["types"].items():
            valid_details = {field: "test-value" for field in required_fields}
            _validate_details(module_code, record_type, valid_details)

            if required_fields:
                incomplete = dict(valid_details)
                incomplete.pop(next(iter(required_fields)))
                try:
                    _validate_details(module_code, record_type, incomplete)
                except HTTPException as exc:
                    assert exc.status_code == 422
                else:
                    raise AssertionError(
                        f"{module_code}.{record_type} accepted missing required fields"
                    )


def test_revoked_hospital_membership_blocks_clinical_record_access():
    env = make_environment()
    url = (
        f"/api/hospitals/{env['hospital_id']}/clinical-modules/"
        "doctors/records"
    )
    created = client.post(
        url,
        headers=headers(env["clinician_token"]),
        json={
            "department_id": env["department_id"],
            "record_type": "assessment",
            "patient_hospital_link_id": env["patient_link_id"],
            "encounter_id": env["encounter_id"],
            "title": "Membership revocation check",
            "details": {"assessment": "Restricted record"},
        },
    )
    assert created.status_code == 201, created.text

    db = SessionLocal()
    clinician = db.scalar(
        select(User).where(User.email == "clinician-module@example.com")
    )
    membership = db.scalar(
        select(HospitalMembership).where(
            HospitalMembership.user_id == clinician.id,
            HospitalMembership.hospital_id == env["hospital_id"],
        )
    )
    membership.is_active = False
    db.commit()
    db.close()

    response = client.get(
        f"{url}/{created.json()['id']}",
        headers=headers(env["clinician_token"]),
    )
    assert response.status_code == 404



def test_medical_records_search_detail_and_mrn_update():
    env = make_environment()
    base = f"/api/hospitals/{env['hospital_id']}/medical-records"
    search = client.get(
        f"{base}/patients/search?q=patient-module",
        headers=headers(env["records_token"]),
    )
    assert search.status_code == 200, search.text
    assert len(search.json()) == 1
    assert search.json()[0]["patient_link_id"] == env["patient_link_id"]

    detail = client.get(
        f"{base}/patients/{env['patient_link_id']}",
        headers=headers(env["records_token"]),
    )
    assert detail.status_code == 200, detail.text
    assert len(detail.json()["encounters"]) == 1
    assert "clinical_notes" not in detail.json()

    update = client.patch(
        f"{base}/patients/{env['patient_link_id']}/mrn",
        headers=headers(env["records_token"]),
        json={"local_patient_id": "new-mrn-001"},
    )
    assert update.status_code == 200, update.text
    assert update.json()["local_patient_id"] == "NEW-MRN-001"


def test_medical_records_rejects_staff_without_records_role():
    env = make_environment()
    response = client.get(
        f"/api/hospitals/{env['hospital_id']}/medical-records/patients/search?q=patient-module",
        headers=headers(env["receptionist_token"]),
    )
    assert response.status_code == 403
