import os
from datetime import datetime, timedelta, timezone
import uuid
import pytest
from sqlalchemy.exc import IntegrityError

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
    AuditLog,
    ClinicalNote,
    Department,
    EncounterCareTeam,
    EncounterObservation,
    Hospital,
    HospitalMembership,
    PatientEncounter,
    PatientHospitalLink,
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
    hospital = Hospital(name=name, area="Ilorin", is_active=True)
    db.add(hospital)
    db.flush()
    return hospital


def make_membership(db, user, hospital, role="staff"):
    membership = HospitalMembership(
        user_id=user.id,
        hospital_id=hospital.id,
        role=role,
        is_active=True,
    )
    db.add(membership)
    db.flush()
    return membership


def make_department(db, hospital, name="General"):
    department = Department(
        hospital_id=hospital.id,
        name=name,
        description="",
        is_active=True,
    )
    db.add(department)
    db.flush()
    return department


def make_department_assignment(db, user, department, role):
    assignment = StaffDepartmentAssignment(
        user_id=user.id,
        department_id=department.id,
        role=role,
        is_active=True,
    )
    db.add(assignment)
    db.flush()
    return assignment


def make_patient_link(db, patient, hospital):
    link = PatientHospitalLink(
        patient_id=patient.id,
        hospital_id=hospital.id,
        local_patient_id="LOCAL-" + uuid.uuid4().hex[:8].upper(),
        status="active",
    )
    db.add(link)
    db.flush()
    return link


def make_encounter(db, patient, hospital, department, creator):
    link = make_patient_link(db, patient, hospital)
    encounter = PatientEncounter(
        patient_hospital_link_id=link.id,
        hospital_id=hospital.id,
        department_id=department.id,
        created_by_user_id=creator.id,
        encounter_type="general",
        status="scheduled",
        administrative_note="Initial administrative note",
    )
    db.add(encounter)
    db.flush()
    return encounter


def add_care_team_member(db, encounter, user, assigned_by):
    assignment = EncounterCareTeam(
        encounter_id=encounter.id,
        user_id=user.id,
        assigned_by_user_id=assigned_by.id,
        responsibility="care_team_member",
        is_active=True,
    )
    db.add(assignment)
    db.flush()
    return assignment


def headers(token):
    return {"Authorization": f"Bearer {token}"}


def setup_function():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def teardown_function():
    Base.metadata.drop_all(bind=engine)


def create_basic_environment():
    db = SessionLocal()

    admin, admin_token = make_user(db, "encounteradmin@example.com")
    lead, lead_token = make_user(db, "departmentlead@example.com")
    clinician, clinician_token = make_user(db, "clinician@example.com")
    nurse, nurse_token = make_user(db, "nurse@example.com")
    technician, technician_token = make_user(db, "technician@example.com")
    admin_staff, admin_staff_token = make_user(
        db, "reception@example.com"
    )
    patient, patient_token = make_user(
        db, "patient@example.com", role="patient"
    )

    hospital = make_hospital(db, "Encounter Test Hospital")
    make_membership(db, admin, hospital, "hospital_admin")
    make_membership(db, lead, hospital, "staff")
    make_membership(db, clinician, hospital, "staff")
    make_membership(db, nurse, hospital, "staff")
    make_membership(db, technician, hospital, "staff")
    make_membership(db, admin_staff, hospital, "staff")

    department = make_department(db, hospital)

    make_department_assignment(db, lead, department, "department_lead")
    make_department_assignment(db, clinician, department, "clinician")
    make_department_assignment(db, nurse, department, "nurse")
    make_department_assignment(db, technician, department, "technician")
    make_department_assignment(
        db, admin_staff, department, "administrative_staff"
    )

    make_patient_link(db, patient, hospital)

    ids = {
        "hospital_id": hospital.id,
        "department_id": department.id,
        "patient_uid": patient.patient_uid,
        "admin_id": admin.id,
        "lead_id": lead.id,
        "clinician_id": clinician.id,
        "nurse_id": nurse.id,
        "technician_id": technician.id,
        "admin_staff_id": admin_staff.id,
    }

    tokens = {
        "admin": admin_token,
        "lead": lead_token,
        "clinician": clinician_token,
        "nurse": nurse_token,
        "technician": technician_token,
        "admin_staff": admin_staff_token,
        "patient": patient_token,
    }

    db.commit()
    db.close()
    return ids, tokens


def test_database_rejects_encounter_linked_to_another_hospital():
    db = SessionLocal()

    try:
        patient, _ = make_user(
            db,
            "integritypatient@example.com",
            role="patient",
        )

        creator, _ = make_user(
            db,
            "integritycreator@example.com",
        )

        hospital_a = make_hospital(db, "Integrity Test Hospital A")
        hospital_b = make_hospital(db, "Integrity Test Hospital B")

        department_b = make_department(
            db,
            hospital_b,
            name="Integrity Test Department",
        )

        # This patient link belongs to Hospital A.
        patient_link_a = make_patient_link(
            db,
            patient,
            hospital_a,
        )

        # Save valid parent records before testing the invalid encounter.
        db.commit()

        invalid_encounter = PatientEncounter(
            patient_hospital_link_id=patient_link_a.id,
            hospital_id=hospital_b.id,
            department_id=department_b.id,
            created_by_user_id=creator.id,
            encounter_type="general",
            status="scheduled",
            administrative_note="",
        )

        db.add(invalid_encounter)

        # The composite foreign key must reject this mismatch.
        with pytest.raises(IntegrityError):
            db.flush()

        db.rollback()

    finally:
        db.close()

def create_encounter(ids, tokens, creator="lead"):
    response = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters",
        headers=headers(tokens[creator]),
        json={
            "patient_uid": ids["patient_uid"],
            "department_id": ids["department_id"],
            "encounter_type": "general",
            "administrative_note": "Registration details",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def assign_member(ids, tokens, email):
    return client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{ids['encounter_id']}/care-team",
        headers=headers(tokens["lead"]),
        json={"email": email},
    )


def test_administrative_staff_can_create_and_view_own_encounter():
    ids, tokens = create_basic_environment()

    created = create_encounter(ids, tokens, creator="admin_staff")

    assert created["patient_uid"] == ids["patient_uid"]
    assert created["status"] == "scheduled"

    viewed = client.get(
        f"/api/hospitals/{ids['hospital_id']}/encounters/{created['id']}",
        headers=headers(tokens["admin_staff"]),
    )

    assert viewed.status_code == 200
    assert viewed.json()["patient_uid"] == ids["patient_uid"]



def test_clinical_creator_is_automatically_added_to_care_team():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens, creator="lead")

    # The department lead who created the encounter
    # should immediately be able to view it.
    response = client.get(
        f"/api/hospitals/{ids['hospital_id']}/encounters/{created['id']}",
        headers=headers(tokens["lead"]),
    )

    assert response.status_code == 200

    # Confirm that the creator was actually added
    # to the encounter care team.
    db = SessionLocal()

    assignment = db.scalar(
        select(EncounterCareTeam).where(
            EncounterCareTeam.encounter_id == created["id"],
            EncounterCareTeam.user_id == ids["lead_id"],
            EncounterCareTeam.is_active.is_(True),
        )
    )

    assert assignment is not None
    assert assignment.responsibility == "encounter_creator"

    db.close()

    # The creator should also be able to use permitted
    # clinical endpoints.
    note_response = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{created['id']}/notes",
        headers=headers(tokens["lead"]),
        json={
            "note_type": "clinical",
            "content": "Initial clinical assessment.",
        },
    )

    assert note_response.status_code == 201


def test_encounter_creation_rejects_inactive_patient_link():
    ids, tokens = create_basic_environment()

    db = SessionLocal()

    patient = db.scalar(
        select(User).where(
            User.patient_uid == ids["patient_uid"]
        )
    )

    patient_link = db.scalar(
        select(PatientHospitalLink).where(
            PatientHospitalLink.patient_id == patient.id,
            PatientHospitalLink.hospital_id == ids["hospital_id"],
        )
    )

    assert patient_link is not None

    patient_link.status = "inactive"
    db.commit()
    db.close()

    response = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters",
        headers=headers(tokens["lead"]),
        json={
            "patient_uid": ids["patient_uid"],
            "department_id": ids["department_id"],
            "encounter_type": "general",
            "administrative_note": "Registration details",
        },
    )

    assert response.status_code == 404
    assert response.json()["detail"] == (
        "Patient is not linked to this hospital."
    )



def test_multiple_active_encounters_are_allowed():
    ids, tokens = create_basic_environment()

    first = create_encounter(ids, tokens)
    second = create_encounter(ids, tokens)

    assert first["id"] != second["id"]
    assert first["status"] == "scheduled"
    assert second["status"] == "scheduled"


def test_unassigned_clinician_cannot_view_encounter():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens)

    response = client.get(
        f"/api/hospitals/{ids['hospital_id']}/encounters/{created['id']}",
        headers=headers(tokens["clinician"]),
    )

    assert response.status_code == 404


def test_department_lead_can_assign_clinician_to_care_team():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens)
    ids["encounter_id"] = created["id"]

    response = assign_member(
        ids, tokens, "clinician@example.com"
    )

    assert response.status_code == 201
    assert response.json()["staff_email"] == "clinician@example.com"


def test_assigned_clinician_can_create_and_read_clinical_note():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens)
    ids["encounter_id"] = created["id"]

    assigned = assign_member(
        ids, tokens, "clinician@example.com"
    )
    assert assigned.status_code == 201

    created_note = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{created['id']}/notes",
        headers=headers(tokens["clinician"]),
        json={
            "note_type": "clinical",
            "content": "Clinical assessment for testing.",
        },
    )

    assert created_note.status_code == 201

    notes = client.get(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{created['id']}/notes",
        headers=headers(tokens["clinician"]),
    )

    assert notes.status_code == 200
    assert len(notes.json()) == 1
    assert notes.json()[0]["content"] == "Clinical assessment for testing."


def test_nurse_can_create_nursing_note_but_not_clinical_note():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens)
    ids["encounter_id"] = created["id"]

    assigned = assign_member(ids, tokens, "nurse@example.com")
    assert assigned.status_code == 201

    nursing = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{created['id']}/notes",
        headers=headers(tokens["nurse"]),
        json={
            "note_type": "nursing",
            "content": "Routine nursing observation.",
        },
    )
    assert nursing.status_code == 201

    clinical = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{created['id']}/notes",
        headers=headers(tokens["nurse"]),
        json={
            "note_type": "clinical",
            "content": "Restricted clinical note.",
        },
    )
    assert clinical.status_code == 403


def test_technician_can_create_technical_note_but_not_observations():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens)
    ids["encounter_id"] = created["id"]

    assigned = assign_member(ids, tokens, "technician@example.com")
    assert assigned.status_code == 201

    note = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{created['id']}/notes",
        headers=headers(tokens["technician"]),
        json={
            "note_type": "technical",
            "content": "Equipment check completed.",
        },
    )
    assert note.status_code == 201

    observation = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{created['id']}/observations",
        headers=headers(tokens["technician"]),
        json={
            "observation_type": "pulse",
            "value": "72",
            "unit": "bpm",
        },
    )
    assert observation.status_code == 403


def test_nurse_can_record_observations():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens)
    ids["encounter_id"] = created["id"]

    assigned = assign_member(ids, tokens, "nurse@example.com")
    assert assigned.status_code == 201

    response = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{created['id']}/observations",
        headers=headers(tokens["nurse"]),
        json={
            "observation_type": "temperature",
            "value": "37.0",
            "unit": "C",
        },
    )

    assert response.status_code == 201


def test_administrative_staff_cannot_create_clinical_notes():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens, creator="admin_staff")

    response = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{created['id']}/notes",
        headers=headers(tokens["admin_staff"]),
        json={
            "note_type": "clinical",
            "content": "Should not be allowed.",
        },
    )

    assert response.status_code == 403


def test_administrative_staff_cannot_assign_care_team():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens, creator="admin_staff")
    ids["encounter_id"] = created["id"]

    response = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{created['id']}/care-team",
        headers=headers(tokens["admin_staff"]),
        json={"email": "clinician@example.com"},
    )

    assert response.status_code == 403


def test_administrative_staff_cannot_edit_clinical_note_or_observations():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens, creator="admin_staff")

    note = client.get(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{created['id']}/notes",
        headers=headers(tokens["admin_staff"]),
    )
    observation = client.get(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{created['id']}/observations",
        headers=headers(tokens["admin_staff"]),
    )

    assert note.status_code == 403
    assert observation.status_code == 403


def test_department_assignment_revocation_blocks_clinical_access():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens)
    ids["encounter_id"] = created["id"]

    assigned = assign_member(ids, tokens, "clinician@example.com")
    assert assigned.status_code == 201

    db = SessionLocal()
    assignment = db.scalar(
        select(StaffDepartmentAssignment).where(
            StaffDepartmentAssignment.user_id == ids["clinician_id"],
            StaffDepartmentAssignment.department_id == ids["department_id"],
        )
    )
    assignment.is_active = False
    db.commit()
    db.close()

    response = client.get(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{created['id']}/notes",
        headers=headers(tokens["clinician"]),
    )

    assert response.status_code == 404


def test_hospital_membership_revocation_blocks_clinical_access():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens)
    ids["encounter_id"] = created["id"]

    assigned = assign_member(ids, tokens, "clinician@example.com")
    assert assigned.status_code == 201

    db = SessionLocal()
    membership = db.scalar(
        select(HospitalMembership).where(
            HospitalMembership.user_id == ids["clinician_id"],
            HospitalMembership.hospital_id == ids["hospital_id"],
        )
    )
    membership.is_active = False
    db.commit()
    db.close()

    response = client.get(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{created['id']}/notes",
        headers=headers(tokens["clinician"]),
    )

    assert response.status_code == 404


def test_department_deactivation_blocks_clinical_access():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens)
    ids["encounter_id"] = created["id"]

    assigned = assign_member(ids, tokens, "clinician@example.com")
    assert assigned.status_code == 201

    db = SessionLocal()
    department = db.get(Department, ids["department_id"])
    department.is_active = False
    db.commit()
    db.close()

    response = client.get(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{created['id']}/notes",
        headers=headers(tokens["clinician"]),
    )

    assert response.status_code == 404


def test_care_team_revocation_blocks_clinical_access():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens)
    ids["encounter_id"] = created["id"]

    assigned = assign_member(ids, tokens, "clinician@example.com")
    assert assigned.status_code == 201

    revoked = client.delete(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{created['id']}/care-team/{ids['clinician_id']}",
        headers=headers(tokens["lead"]),
    )
    assert revoked.status_code == 200

    notes = client.get(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{created['id']}/notes",
        headers=headers(tokens["clinician"]),
    )
    assert notes.status_code == 404


def test_cross_hospital_encounter_access_is_blocked():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens)

    db = SessionLocal()
    other_admin, other_token = make_user(db, "otheradmin@example.com")
    other_hospital = make_hospital(db, "Other Hospital")
    make_membership(db, other_admin, other_hospital, "hospital_admin")
    other_hospital_id = other_hospital.id
    db.commit()
    db.close()

    response = client.get(
        f"/api/hospitals/{other_hospital_id}/encounters/{created['id']}",
        headers=headers(other_token),
    )

    assert response.status_code == 404


def test_only_department_lead_can_assign_care_team():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens)
    ids["encounter_id"] = created["id"]

    response = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{created['id']}/care-team",
        headers=headers(tokens["clinician"]),
        json={"email": "nurse@example.com"},
    )

    assert response.status_code == 403


def test_clinical_note_and_observation_content_are_not_written_to_audit():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens)
    ids["encounter_id"] = created["id"]

    assigned = assign_member(ids, tokens, "clinician@example.com")
    assert assigned.status_code == 201

    private_note = "PRIVATE-CLINICAL-CONTENT-TEST"
    private_value = "PRIVATE-OBSERVATION-VALUE-TEST"

    note = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{created['id']}/notes",
        headers=headers(tokens["clinician"]),
        json={"note_type": "clinical", "content": private_note},
    )
    assert note.status_code == 201

    observation = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters/"
        f"{created['id']}/observations",
        headers=headers(tokens["clinician"]),
        json={
            "observation_type": "pulse",
            "value": private_value,
            "unit": "bpm",
        },
    )
    assert observation.status_code == 201

    db = SessionLocal()
    audit_rows = db.scalars(select(AuditLog)).all()
    audit_text = " ".join(
        f"{row.action} {row.resource_type} {row.resource_id} {row.outcome}"
        for row in audit_rows
    )
    db.close()

    assert private_note not in audit_text
    assert private_value not in audit_text


def test_timezone_aware_schedule_is_normalized_to_utc():
    ids, tokens = create_basic_environment()

    scheduled = datetime(
        2026, 11, 26, 12, 0,
        tzinfo=timezone(timedelta(hours=1)),
    )

    response = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters",
        headers=headers(tokens["lead"]),
        json={
            "patient_uid": ids["patient_uid"],
            "department_id": ids["department_id"],
            "scheduled_at": scheduled.isoformat(),
        },
    )

    assert response.status_code == 201, response.text

    db = SessionLocal()
    encounter = db.get(PatientEncounter, response.json()["id"])
    assert encounter.scheduled_at == datetime(2026, 11, 26, 11, 0)
    db.close()


def test_clinician_cannot_edit_administrative_note():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens)
    ids["encounter_id"] = created["id"]

    assigned = assign_member(ids, tokens, "clinician@example.com")
    assert assigned.status_code == 201

    response = client.patch(
        f"/api/hospitals/{ids['hospital_id']}/encounters/{created['id']}",
        headers=headers(tokens["clinician"]),
        json={"administrative_note": "Unauthorized change"},
    )

    assert response.status_code == 403


def test_administrative_staff_can_cancel_scheduled_encounter():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens, creator="admin_staff")

    response = client.patch(
        f"/api/hospitals/{ids['hospital_id']}/encounters/{created['id']}",
        headers=headers(tokens["admin_staff"]),
        json={"status": "cancelled"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"


def test_clinical_encounter_status_transition():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens)
    ids["encounter_id"] = created["id"]

    assigned = assign_member(ids, tokens, "clinician@example.com")
    assert assigned.status_code == 201

    started = client.patch(
        f"/api/hospitals/{ids['hospital_id']}/encounters/{created['id']}",
        headers=headers(tokens["clinician"]),
        json={"status": "in_progress"},
    )
    assert started.status_code == 200
    assert started.json()["status"] == "in_progress"

    completed = client.patch(
        f"/api/hospitals/{ids['hospital_id']}/encounters/{created['id']}",
        headers=headers(tokens["clinician"]),
        json={"status": "completed"},
    )
    assert completed.status_code == 200
    assert completed.json()["status"] == "completed"

    reopened = client.patch(
        f"/api/hospitals/{ids['hospital_id']}/encounters/{created['id']}",
        headers=headers(tokens["clinician"]),
        json={"status": "in_progress"},
    )
    assert reopened.status_code == 409


def close_test_encounter(ids, tokens, final_status):
    """Create an encounter, assign a clinician, and close it."""
    creator = "admin_staff" if final_status == "cancelled" else "lead"

    created = create_encounter(ids, tokens, creator=creator)
    encounter_id = created["id"]

    assigned = assign_member(
        {**ids, "encounter_id": encounter_id},
        tokens,
        "clinician@example.com",
    )
    assert assigned.status_code == 201, assigned.text

    url = (
        f"/api/hospitals/{ids['hospital_id']}"
        f"/encounters/{encounter_id}"
    )

    if final_status == "completed":
        started = client.patch(
            url,
            headers=headers(tokens["clinician"]),
            json={"status": "in_progress"},
        )
        assert started.status_code == 200, started.text

        closed = client.patch(
            url,
            headers=headers(tokens["clinician"]),
            json={"status": "completed"},
        )
    else:
        closed = client.patch(
            url,
            headers=headers(tokens["admin_staff"]),
            json={"status": "cancelled"},
        )

    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] == final_status

    return encounter_id



def test_administrative_staff_can_edit_own_administrative_note():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens, creator="admin_staff")

    response = client.patch(
        f"/api/hospitals/{ids['hospital_id']}/encounters/{created['id']}",
        headers=headers(tokens["admin_staff"]),
        json={"administrative_note": "Updated registration details"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["administrative_note"] == "Updated registration details"


def test_administrative_staff_cannot_edit_another_staff_encounter():
    ids, tokens = create_basic_environment()
    created = create_encounter(ids, tokens, creator="lead")

    response = client.patch(
        f"/api/hospitals/{ids['hospital_id']}/encounters/{created['id']}",
        headers=headers(tokens["admin_staff"]),
        json={"administrative_note": "Unauthorized change"},
    )

    assert response.status_code == 404


def test_clinical_notes_cannot_be_added_to_completed_encounter():
    ids, tokens = create_basic_environment()
    encounter_id = close_test_encounter(ids, tokens, "completed")

    response = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters/{encounter_id}/notes",
        headers=headers(tokens["clinician"]),
        json={
            "note_type": "clinical",
            "content": "Attempted note after completion",
        },
    )

    assert response.status_code == 409


def test_clinical_notes_cannot_be_added_to_cancelled_encounter():
    ids, tokens = create_basic_environment()
    encounter_id = close_test_encounter(ids, tokens, "cancelled")

    response = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters/{encounter_id}/notes",
        headers=headers(tokens["clinician"]),
        json={
            "note_type": "clinical",
            "content": "Attempted note after cancellation",
        },
    )

    assert response.status_code == 409


def test_observations_cannot_be_added_to_completed_encounter():
    ids, tokens = create_basic_environment()
    encounter_id = close_test_encounter(ids, tokens, "completed")

    response = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters/{encounter_id}/observations",
        headers=headers(tokens["clinician"]),
        json={
            "observation_type": "pulse",
            "value": "80",
            "unit": "bpm",
        },
    )

    assert response.status_code == 409


def test_observations_cannot_be_added_to_cancelled_encounter():
    ids, tokens = create_basic_environment()
    encounter_id = close_test_encounter(ids, tokens, "cancelled")

    response = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters/{encounter_id}/observations",
        headers=headers(tokens["clinician"]),
        json={
            "observation_type": "pulse",
            "value": "80",
            "unit": "bpm",
        },
    )

    assert response.status_code == 409


def test_care_team_cannot_be_assigned_to_completed_encounter():
    ids, tokens = create_basic_environment()
    encounter_id = close_test_encounter(ids, tokens, "completed")

    response = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters/{encounter_id}/care-team",
        headers=headers(tokens["lead"]),
        json={"email": "nurse@example.com"},
    )

    assert response.status_code == 409


def test_care_team_cannot_be_assigned_to_cancelled_encounter():
    ids, tokens = create_basic_environment()
    encounter_id = close_test_encounter(ids, tokens, "cancelled")

    response = client.post(
        f"/api/hospitals/{ids['hospital_id']}/encounters/{encounter_id}/care-team",
        headers=headers(tokens["lead"]),
        json={"email": "nurse@example.com"},
    )

    assert response.status_code == 409
