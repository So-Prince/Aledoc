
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
    PatientHospitalLink,
    User,
    SessionToken,
    Notification,
    Referral,
)
from app.security import (
    hash_password,
    create_session_token,
    hash_session_token,
    session_expiry,
)
from app.permissions import notify_hospital_members


def _make_user(db, *, email, role):
    user = User(
        patient_uid=(
            "ALD-" + email.split("@")[0].upper()[:12].ljust(6, "X")
        ),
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


def _make_hospital(db, name):
    hospital = Hospital(
        name=name,
        area="Ilorin",
        is_active=True,
    )
    db.add(hospital)
    db.flush()
    return hospital


def _make_membership(db, user, hospital, role):
    membership = HospitalMembership(
        user_id=user.id,
        hospital_id=hospital.id,
        role=role,
        is_active=True,
    )
    db.add(membership)
    return membership


def _make_link(db, patient, hospital):
    link = PatientHospitalLink(
        patient_id=patient.id,
        hospital_id=hospital.id,
        status="active",
    )
    db.add(link)
    return link


def setup_function():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def teardown_function():
    Base.metadata.drop_all(bind=engine)


def test_cross_hospital_patient_and_referral_access_is_denied():
    db = SessionLocal()

    patient, patient_token = _make_user(
        db,
        email="patient1@example.com",
        role="patient",
    )

    staff_a, token_a = _make_user(
        db,
        email="staffa@example.com",
        role="hospital_staff",
    )

    staff_b, token_b = _make_user(
        db,
        email="staffb@example.com",
        role="hospital_staff",
    )

    hospital_a = _make_hospital(db, "Hospital A")
    hospital_b = _make_hospital(db, "Hospital B")

    _make_membership(db, staff_a, hospital_a, "hospital_admin")
    _make_membership(db, staff_b, hospital_b, "hospital_admin")
    _make_link(db, patient, hospital_a)

    hospital_a_id = hospital_a.id
    hospital_b_id = hospital_b.id
    patient_uid = patient.patient_uid

    db.commit()
    db.close()

    client = TestClient(app)

    denied = client.get(
        f"/api/hospitals/{hospital_b_id}/patients",
        headers={"Authorization": f"Bearer {token_a}"},
    )

    assert denied.status_code == 404

    created = client.post(
        f"/api/referrals?from_hospital_id={hospital_a_id}",
        headers={"Authorization": f"Bearer {token_a}"},
        json={
            "patient_uid": patient_uid,
            "to_hospital_id": hospital_b_id,
            "reason": "Specialist assessment requested.",
        },
    )

    assert created.status_code == 201
    referral_id = created.json()["id"]

    # Destination hospital cannot see the referral before consent.
    before_consent = client.get(
        f"/api/referrals/{referral_id}",
        headers={"Authorization": f"Bearer {token_b}"},
    )

    assert before_consent.status_code == 404

    incoming_before_consent = client.get(
        f"/api/referrals/incoming?hospital_id={hospital_b_id}",
        headers={"Authorization": f"Bearer {token_b}"},
    )

    assert incoming_before_consent.status_code == 200
    assert incoming_before_consent.json() == []

    consent = client.post(
        f"/api/referrals/{referral_id}/consent",
        headers={"Authorization": f"Bearer {patient_token}"},
        json={"consent": True},
    )

    assert consent.status_code == 200
    assert consent.json()["status"] == "pending"

    visible_after_consent = client.get(
        f"/api/referrals/{referral_id}",
        headers={"Authorization": f"Bearer {token_b}"},
    )

    assert visible_after_consent.status_code == 200

    incoming_after_consent = client.get(
        f"/api/referrals/incoming?hospital_id={hospital_b_id}",
        headers={"Authorization": f"Bearer {token_b}"},
    )

    assert len(incoming_after_consent.json()) == 1

    # Destination hospital accepts the referral.
    response = client.post(
        f"/api/referrals/{referral_id}/respond",
        headers={"Authorization": f"Bearer {token_b}"},
        json={
            "decision": "accepted",
            "response_note": "Referral accepted.",
        },
    )

    assert response.status_code == 200
    assert response.json()["status"] == "accepted"

    # A second response must not overwrite the first.
    duplicate_response = client.post(
        f"/api/referrals/{referral_id}/respond",
        headers={"Authorization": f"Bearer {token_b}"},
        json={
            "decision": "declined",
            "response_note": "Attempted second response.",
        },
    )

    assert duplicate_response.status_code == 409

    # Acceptance creates the destination patient link.
    db = SessionLocal()

    destination_link = db.scalar(
        select(PatientHospitalLink).where(
            PatientHospitalLink.patient_id == patient.id,
            PatientHospitalLink.hospital_id == hospital_b_id,
            PatientHospitalLink.status == "active",
        )
    )

    db.close()

    assert destination_link is not None


def test_patient_account_cannot_be_added_as_hospital_staff():
    db = SessionLocal()

    admin, admin_token = _make_user(
        db,
        email="admin@example.com",
        role="hospital_staff",
    )

    patient, _ = _make_user(
        db,
        email="patient@example.com",
        role="patient",
    )

    hospital = _make_hospital(db, "Hospital A")
    _make_membership(db, admin, hospital, "hospital_admin")

    hospital_id = hospital.id
    patient_email = patient.email

    db.commit()
    db.close()

    client = TestClient(app)

    response = client.post(
        f"/api/hospitals/{hospital_id}/members",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={
            "email": patient_email,
            "role": "doctor",
        },
    )

    assert response.status_code == 404

    db = SessionLocal()

    membership = db.scalar(
        select(HospitalMembership).where(
            HospitalMembership.user_id == patient.id,
            HospitalMembership.hospital_id == hospital_id,
        )
    )

    db.close()

    assert membership is None


def test_staff_role_cannot_link_patients():
    db = SessionLocal()

    staff, token = _make_user(
        db,
        email="ordinary-staff@example.com",
        role="hospital_staff",
    )

    patient, _ = _make_user(
        db,
        email="patient2@example.com",
        role="patient",
    )

    hospital = _make_hospital(db, "Hospital A")
    _make_membership(db, staff, hospital, "staff")

    hospital_id = hospital.id
    patient_uid = patient.patient_uid

    db.commit()
    db.close()

    client = TestClient(app)

    response = client.post(
        f"/api/hospitals/{hospital_id}/patients",
        headers={"Authorization": f"Bearer {token}"},
        json={"patient_uid": patient_uid},
    )

    assert response.status_code == 403


def test_inactive_membership_cannot_access_hospital():
    db = SessionLocal()

    staff, token = _make_user(
        db,
        email="inactive-member@example.com",
        role="hospital_staff",
    )

    hospital = _make_hospital(db, "Hospital A")

    membership = _make_membership(
        db,
        staff,
        hospital,
        "hospital_admin",
    )

    membership.is_active = False

    hospital_id = hospital.id

    db.commit()
    db.close()

    client = TestClient(app)

    response = client.get(
        f"/api/hospitals/{hospital_id}/patients",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 404


def test_inactive_hospital_cannot_be_accessed_by_member():
    db = SessionLocal()

    staff, token = _make_user(
        db,
        email="member@example.com",
        role="hospital_staff",
    )

    hospital = _make_hospital(db, "Inactive Hospital")
    _make_membership(db, staff, hospital, "hospital_admin")

    hospital.is_active = False
    hospital_id = hospital.id

    db.commit()
    db.close()

    client = TestClient(app)

    response = client.get(
        f"/api/hospitals/{hospital_id}/patients",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 404


def test_patient_notifications_are_private_to_recipient():
    db = SessionLocal()

    patient_a, token_a = _make_user(
        db,
        email="patienta@example.com",
        role="patient",
    )

    patient_b, token_b = _make_user(
        db,
        email="patientb@example.com",
        role="patient",
    )

    notification = Notification(
        recipient_user_id=patient_a.id,
        event_type="test",
        title="Private notification",
        message="Only recipient should see this.",
    )

    db.add(notification)
    db.commit()

    notification_id = notification.id
    db.close()

    client = TestClient(app)

    a_result = client.get(
        "/api/notifications/me",
        headers={"Authorization": f"Bearer {token_a}"},
    )

    b_result = client.get(
        "/api/notifications/me",
        headers={"Authorization": f"Bearer {token_b}"},
    )

    assert a_result.status_code == 200
    assert len(a_result.json()) == 1

    assert b_result.status_code == 200
    assert b_result.json() == []

    # Patient B cannot mark Patient A's notification as read.
    denied = client.patch(
        f"/api/notifications/{notification_id}/read",
        headers={"Authorization": f"Bearer {token_b}"},
    )

    assert denied.status_code == 404

    # The intended recipient can mark it as read.
    allowed = client.patch(
        f"/api/notifications/{notification_id}/read",
        headers={"Authorization": f"Bearer {token_a}"},
    )

    assert allowed.status_code == 200

    db = SessionLocal()

    stored = db.get(Notification, notification_id)

    db.close()

    assert stored.is_read is True


def test_only_referral_patient_can_consent_and_consent_once():
    db = SessionLocal()

    patient, patient_token = _make_user(
        db,
        email="referral-owner@example.com",
        role="patient",
    )

    other_patient, other_token = _make_user(
        db,
        email="other-patient@example.com",
        role="patient",
    )

    source_admin, source_token = _make_user(
        db,
        email="source-admin@example.com",
        role="hospital_staff",
    )

    destination_admin, _ = _make_user(
        db,
        email="destination-admin@example.com",
        role="hospital_staff",
    )

    source = _make_hospital(db, "Source Hospital")
    destination = _make_hospital(db, "Destination Hospital")

    _make_membership(db, source_admin, source, "hospital_admin")
    _make_membership(db, destination_admin, destination, "hospital_admin")
    _make_link(db, patient, source)

    patient_uid = patient.patient_uid
    destination_id = destination.id

    db.commit()
    db.close()

    client = TestClient(app)

    created = client.post(
        f"/api/referrals?from_hospital_id={source.id}",
        headers={"Authorization": f"Bearer {source_token}"},
        json={
            "patient_uid": patient_uid,
            "to_hospital_id": destination_id,
            "reason": "Specialist consultation required.",
        },
    )

    assert created.status_code == 201
    referral_id = created.json()["id"]

    # Another patient must not be able to consent.
    wrong_patient_consent = client.post(
        f"/api/referrals/{referral_id}/consent",
        headers={"Authorization": f"Bearer {other_token}"},
        json={"consent": True},
    )

    assert wrong_patient_consent.status_code == 404

    # The actual patient can consent.
    valid_consent = client.post(
        f"/api/referrals/{referral_id}/consent",
        headers={"Authorization": f"Bearer {patient_token}"},
        json={"consent": True},
    )

    assert valid_consent.status_code == 200
    assert valid_consent.json()["status"] == "pending"

    # The same patient cannot submit consent again.
    duplicate_consent = client.post(
        f"/api/referrals/{referral_id}/consent",
        headers={"Authorization": f"Bearer {patient_token}"},
        json={"consent": True},
    )

    assert duplicate_consent.status_code == 409


def test_ordinary_staff_cannot_view_patients_or_referrals():
    db = SessionLocal()

    staff, token = _make_user(
        db,
        email="restricted-staff@example.com",
        role="hospital_staff",
    )

    patient, _ = _make_user(
        db,
        email="restricted-patient@example.com",
        role="patient",
    )

    hospital = _make_hospital(db, "Restricted Hospital")

    _make_membership(db, staff, hospital, "staff")
    _make_link(db, patient, hospital)

    hospital_id = hospital.id

    db.commit()
    db.close()

    client = TestClient(app)

    patient_list = client.get(
        f"/api/hospitals/{hospital_id}/patients",
        headers={"Authorization": f"Bearer {token}"},
    )

    referral_list = client.get(
        f"/api/referrals/incoming?hospital_id={hospital_id}",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert patient_list.status_code == 403
    assert referral_list.status_code == 403


def test_unrelated_hospital_cannot_view_consented_referral():
    db = SessionLocal()

    patient, patient_token = _make_user(
        db,
        email="shared-patient@example.com",
        role="patient",
    )

    source_admin, source_token = _make_user(
        db,
        email="source-hospital-admin@example.com",
        role="hospital_staff",
    )

    destination_admin, destination_token = _make_user(
        db,
        email="destination-hospital-admin@example.com",
        role="hospital_staff",
    )

    outsider_admin, outsider_token = _make_user(
        db,
        email="unrelated-hospital-admin@example.com",
        role="hospital_staff",
    )

    source = _make_hospital(db, "Referral Source")
    destination = _make_hospital(db, "Referral Destination")
    unrelated = _make_hospital(db, "Unrelated Hospital")

    _make_membership(db, source_admin, source, "hospital_admin")
    _make_membership(db, destination_admin, destination, "hospital_admin")
    _make_membership(db, outsider_admin, unrelated, "hospital_admin")

    _make_link(db, patient, source)

    patient_uid = patient.patient_uid
    source_id = source.id
    destination_id = destination.id

    db.commit()
    db.close()

    client = TestClient(app)

    created = client.post(
        f"/api/referrals?from_hospital_id={source_id}",
        headers={"Authorization": f"Bearer {source_token}"},
        json={
            "patient_uid": patient_uid,
            "to_hospital_id": destination_id,
            "reason": "Specialist consultation required.",
        },
    )

    assert created.status_code == 201
    referral_id = created.json()["id"]

    consent = client.post(
        f"/api/referrals/{referral_id}/consent",
        headers={"Authorization": f"Bearer {patient_token}"},
        json={"consent": True},
    )

    assert consent.status_code == 200

    # The intended destination can see the consented referral.
    destination_access = client.get(
        f"/api/referrals/{referral_id}",
        headers={"Authorization": f"Bearer {destination_token}"},
    )

    assert destination_access.status_code == 200

    # An unrelated hospital cannot see the same referral.
    outsider_access = client.get(
        f"/api/referrals/{referral_id}",
        headers={"Authorization": f"Bearer {outsider_token}"},
    )

    assert outsider_access.status_code == 404


def test_duplicate_patient_link_request_updates_existing_link():
    db = SessionLocal()

    staff, token = _make_user(
        db,
        email="link-admin@example.com",
        role="hospital_staff",
    )

    patient, _ = _make_user(
        db,
        email="link-patient@example.com",
        role="patient",
    )

    hospital = _make_hospital(db, "Link Test Hospital")
    _make_membership(db, staff, hospital, "hospital_admin")

    hospital_id = hospital.id
    patient_uid = patient.patient_uid

    db.commit()
    db.close()

    client = TestClient(app)
    headers = {"Authorization": f"Bearer {token}"}

    first = client.post(
        f"/api/hospitals/{hospital_id}/patients",
        headers=headers,
        json={
            "patient_uid": patient_uid,
            "local_patient_id": "LOCAL-001",
        },
    )

    second = client.post(
        f"/api/hospitals/{hospital_id}/patients",
        headers=headers,
        json={
            "patient_uid": patient_uid,
            "local_patient_id": "LOCAL-UPDATED",
        },
    )

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert second.json()["local_patient_id"] == "LOCAL-UPDATED"


def test_hospital_cannot_refer_patient_to_itself():
    db = SessionLocal()

    staff, token = _make_user(
        db,
        email="self-referral-admin@example.com",
        role="hospital_staff",
    )

    patient, _ = _make_user(
        db,
        email="consenting-patient@example.com",
        role="patient",
    )

    hospital = _make_hospital(db, "Self Referral Hospital")
    _make_membership(db, staff, hospital, "hospital_admin")
    _make_link(db, patient, hospital)

    hospital_id = hospital.id
    patient_uid = patient.patient_uid

    db.commit()
    db.close()

    client = TestClient(app)

    response = client.post(
        f"/api/referrals?from_hospital_id={hospital_id}",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "patient_uid": patient_uid,
            "to_hospital_id": hospital_id,
            "reason": "Specialist assessment requested.",
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"] == (
        "A referral must target a different hospital."
    )



def test_referral_notifications_only_reach_authorized_hospital_roles():
    db = SessionLocal()

    hospital = _make_hospital(db, "Notification Role Test Hospital")

    recipients = {}

    for role in (
        "hospital_admin",
        "doctor",
        "referral_coordinator",
        "staff",
    ):
        user, token = _make_user(
            db,
            email=f"notify-{role.replace('_', '-')}@example.com",
            role="hospital_staff",
        )
        _make_membership(db, user, hospital, role)
        recipients[role] = token

    notify_hospital_members(
        db,
        hospital_id=hospital.id,
        event_type="referral.received",
        title="New incoming referral",
        message="A patient has consented to a referral to your hospital.",
        resource_type="referral",
        resource_id=123,
    )

    db.commit()
    db.close()

    client = TestClient(app)

    for role, token in recipients.items():
        response = client.get(
            "/api/notifications/me",
            headers={"Authorization": f"Bearer {token}"},
        )

        assert response.status_code == 200

        if role == "staff":
            assert response.json() == []
        else:
            assert len(response.json()) == 1
            assert response.json()[0]["event_type"] == "referral.received"


def test_notification_referral_id_does_not_bypass_referral_authorization():
    db = SessionLocal()

    patient, patient_token = _make_user(
        db,
        email="resource-patient@example.com",
        role="patient",
    )

    source_admin, source_token = _make_user(
        db,
        email="resource-source-admin@example.com",
        role="hospital_staff",
    )

    destination_admin, destination_token = _make_user(
        db,
        email="resource-destination-admin@example.com",
        role="hospital_staff",
    )

    destination_staff, staff_token = _make_user(
        db,
        email="notify-destination-staff@example.com",
        role="hospital_staff",
    )

    source = _make_hospital(db, "Resource Source Hospital")
    destination = _make_hospital(db, "Resource Destination Hospital")

    _make_membership(db, source_admin, source, "hospital_admin")
    _make_membership(db, destination_admin, destination, "hospital_admin")
    _make_membership(db, destination_staff, destination, "staff")
    _make_link(db, patient, source)

    patient_uid = patient.patient_uid
    source_id = source.id
    destination_id = destination.id
    destination_id_for_notification = destination.id

    db.commit()
    db.close()

    client = TestClient(app)

    created = client.post(
        f"/api/referrals?from_hospital_id={source_id}",
        headers={"Authorization": f"Bearer {source_token}"},
        json={
            "patient_uid": patient_uid,
            "to_hospital_id": destination_id,
            "reason": "Specialist assessment requested.",
        },
    )

    assert created.status_code == 201
    referral_id = created.json()["id"]

    consent = client.post(
        f"/api/referrals/{referral_id}/consent",
        headers={"Authorization": f"Bearer {patient_token}"},
        json={"consent": True},
    )

    assert consent.status_code == 200

    # Simulate an already-existing or otherwise disclosed notification
    # containing the referral ID. The ID must not grant access.
    db = SessionLocal()
    db.add(
        Notification(
            recipient_user_id=destination_staff.id,
            hospital_id=destination_id_for_notification,
            event_type="referral.received",
            title="Referral notification",
            message="A referral notification was received.",
            resource_type="referral",
            resource_id=referral_id,
        )
    )
    db.commit()
    db.close()

    notifications = client.get(
        "/api/notifications/me",
        headers={"Authorization": f"Bearer {staff_token}"},
    )

    assert notifications.status_code == 200
    assert len(notifications.json()) == 1
    assert notifications.json()[0]["resource_id"] == referral_id

    denied = client.get(
        f"/api/referrals/{referral_id}",
        headers={"Authorization": f"Bearer {staff_token}"},
    )

    assert denied.status_code == 404
