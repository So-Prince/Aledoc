import os

# Set test configuration before importing the application modules.
os.environ["APP_ENV"] = "test"
os.environ["SECRET_KEY"] = "test-only-secret-key-do-not-use-in-production-123456789"
os.environ["DATABASE_URL"] = "sqlite:///./aledoc_stage2_test.db"
os.environ["EMAIL_BACKEND"] = "console"
os.environ["LOGIN_MAX_ATTEMPTS"] = "5"
os.environ["LOGIN_WINDOW_MINUTES"] = "15"
os.environ["LOGIN_BLOCK_MINUTES"] = "15"
os.environ["AUTH_REQUEST_MAX_ATTEMPTS"] = "10"
os.environ["AUTH_REQUEST_WINDOW_MINUTES"] = "15"

import pytest
from fastapi.testclient import TestClient
from app.database import Base, engine
from app.main import app
from app.routers import auth as auth_module


@pytest.fixture(autouse=True)
def clean_database():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


def test_registration_login_password_reset_revokes_sessions(client, monkeypatch):
    sent_codes = []
    monkeypatch.setattr(auth_module, "send_email_otp", lambda email, otp, purpose="verification": sent_codes.append((email, otp, purpose)))

    registration = client.post("/api/register", json={
        "name": "Test Patient",
        "email": "patient@example.com",
        "password": "first-secure-password",
    })
    assert registration.status_code == 202
    assert sent_codes[-1][2] == "verification"
    registration_otp = sent_codes[-1][1]

    verified = client.post("/api/verify-email", json={
        "email": "patient@example.com",
        "otp": registration_otp,
    })
    assert verified.status_code == 200
    first_token = verified.json()["access_token"]

    login = client.post("/api/login", json={
        "email": "patient@example.com",
        "password": "first-secure-password",
    })
    assert login.status_code == 200
    second_token = login.json()["access_token"]

    forgot = client.post("/api/password/forgot", json={"email": "patient@example.com"})
    assert forgot.status_code == 202
    assert sent_codes[-1][2] == "password_reset"
    reset_otp = sent_codes[-1][1]

    reset = client.post("/api/password/reset", json={
        "email": "patient@example.com",
        "otp": reset_otp,
        "new_password": "second-secure-password",
    })
    assert reset.status_code == 200

    assert client.get("/api/me", headers={"Authorization": f"Bearer {first_token}"}).status_code == 401
    assert client.get("/api/me", headers={"Authorization": f"Bearer {second_token}"}).status_code == 401

    new_login = client.post("/api/login", json={
        "email": "patient@example.com",
        "password": "second-secure-password",
    })
    assert new_login.status_code == 200
    new_token = new_login.json()["access_token"]
    assert client.get("/api/me", headers={"Authorization": f"Bearer {new_token}"}).status_code == 200


def test_login_is_rate_limited(client, monkeypatch):
    # Create a known account directly so this test focuses on login throttling.
    from app.models import User
    from app.security import hash_password
    from app.database import SessionLocal

    db = SessionLocal()
    db.add(User(
        patient_uid="ALD-TEST000001",
        name="Rate Limit Test",
        email="limited@example.com",
        password_hash=hash_password("correct-password-123"),
        role="patient",
        email_verified=True,
    ))
    db.commit()
    db.close()

    for _ in range(5):
        response = client.post("/api/login", json={
            "email": "limited@example.com",
            "password": "incorrect-password",
        })
        assert response.status_code == 401

    blocked = client.post("/api/login", json={
        "email": "limited@example.com",
        "password": "correct-password-123",
    })
    assert blocked.status_code == 429


def test_registration_otp_is_single_use(client, monkeypatch):
    issued_codes = []

    monkeypatch.setattr(
        auth_module,
        "send_email_otp",
        lambda email, otp, purpose: issued_codes.append((purpose, otp)),
    )

    email = "otp-reuse@example.com"

    registration = client.post(
        "/api/register",
        json={
            "name": "OTP Reuse Test",
            "email": email,
            "password": "OriginalPassword123!",
        },
    )

    assert registration.status_code == 202

    otp = issued_codes[-1][1]

    first_verification = client.post(
        "/api/verify-email",
        json={"email": email, "otp": otp},
    )

    assert first_verification.status_code == 200

    second_verification = client.post(
        "/api/verify-email",
        json={"email": email, "otp": otp},
    )

    assert second_verification.status_code == 400


def test_registration_otp_is_consumed_after_max_failed_attempts(
    client,
    monkeypatch,
):
    issued_codes = []

    monkeypatch.setattr(
        auth_module,
        "send_email_otp",
        lambda email, otp, purpose: issued_codes.append((purpose, otp)),
    )

    email = "otp-exhaustion@example.com"

    registration = client.post(
        "/api/register",
        json={
            "name": "OTP Exhaustion Test",
            "email": email,
            "password": "OriginalPassword123!",
        },
    )

    assert registration.status_code == 202

    correct_otp = issued_codes[-1][1]

    # Submit an incorrect code up to the configured attempt limit.
    for _ in range(auth_module.settings.otp_max_attempts):
        response = client.post(
            "/api/verify-email",
            json={"email": email, "otp": "000000"},
        )

        assert response.status_code == 400

    # Even the correct code must now be rejected.
    final_attempt = client.post(
        "/api/verify-email",
        json={"email": email, "otp": correct_otp},
    )

    assert final_attempt.status_code == 400


def test_password_reset_otp_is_single_use(client, monkeypatch):
    issued_codes = []

    monkeypatch.setattr(
        auth_module,
        "send_email_otp",
        lambda email, otp, purpose: issued_codes.append((purpose, otp)),
    )

    email = "reset-reuse@example.com"

    registration = client.post(
        "/api/register",
        json={
            "name": "Password Reset Test",
            "email": email,
            "password": "OriginalPassword123!",
        },
    )

    assert registration.status_code == 202

    registration_otp = issued_codes[-1][1]

    verification = client.post(
        "/api/verify-email",
        json={"email": email, "otp": registration_otp},
    )

    assert verification.status_code == 200

    forgot = client.post(
        "/api/password/forgot",
        json={"email": email},
    )

    assert forgot.status_code == 202

    reset_otp = issued_codes[-1][1]

    reset_payload = {
        "email": email,
        "otp": reset_otp,
        "new_password": "UpdatedPassword456!",
    }

    first_reset = client.post(
        "/api/password/reset",
        json=reset_payload,
    )

    assert first_reset.status_code == 200

    # Reusing the same OTP must fail.
    second_reset = client.post(
        "/api/password/reset",
        json=reset_payload,
    )

    assert second_reset.status_code == 400

    # Confirm that the new password remains usable.
    login = client.post(
        "/api/login",
        json={
            "email": email,
            "password": "UpdatedPassword456!",
        },
    )

    assert login.status_code == 200


def test_otp_cannot_be_consumed_by_two_independent_sessions():
    from datetime import timedelta

    import pytest
    from fastapi import HTTPException
    from sqlalchemy.orm import sessionmaker

    from app.models import EmailOTP
    from app.security import utcnow
    from app.routers.auth import consume_challenge

    TestSession = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )

    email = "concurrent-otp@example.com"
    now = utcnow()

    # Create one active OTP challenge.
    with TestSession() as setup_db:
        challenge = EmailOTP(
            email=email,
            purpose="registration",
            name="Concurrent OTP Test",
            password_hash="test-password-hash",
            otp_hash="test-otp-hash",
            attempts=1,
            created_at=now,
            expires_at=now + timedelta(minutes=10),
            consumed_at=None,
        )

        setup_db.add(challenge)
        setup_db.commit()
        challenge_id = challenge.id

    first_db = TestSession()
    second_db = TestSession()

    try:
        # Both sessions read the same active challenge.
        first_challenge = first_db.get(EmailOTP, challenge_id)
        second_challenge = second_db.get(EmailOTP, challenge_id)

        assert first_challenge is not None
        assert second_challenge is not None

        assert first_challenge.consumed_at is None
        assert second_challenge.consumed_at is None

        # First request consumes the challenge successfully.
        consume_challenge(first_db, first_challenge)
        first_db.commit()

        # Second request must fail despite having read the
        # challenge before the first request consumed it.
        with pytest.raises(HTTPException) as error:
            consume_challenge(second_db, second_challenge)

        assert error.value.status_code == 409

    finally:
        first_db.close()
        second_db.close()

def test_staff_activation_otp_is_single_use(client, monkeypatch):
    from app.models import User
    from app.security import hash_password

    issued_codes = []

    monkeypatch.setattr(
        auth_module,
        "send_email_otp",
        lambda email, otp, purpose: issued_codes.append((purpose, otp)),
    )

    email = "staff-activation-reuse@example.com"

    # Create a hospital staff account awaiting activation.
    with engine.begin() as connection:
        connection.execute(
            User.__table__.insert().values(
                patient_uid="ALD-STAFFREUSE01",
                name="Activation Test Staff",
                email=email,
                password_hash=hash_password("TemporaryPassword123!"),
                role="hospital_staff",
                email_verified=False,
                is_active=True,
            )
        )

    request_response = client.post(
        "/api/staff/activation/request",
        json={"email": email},
    )

    assert request_response.status_code == 202
    assert issued_codes

    otp = issued_codes[-1][1]

    activation_payload = {
        "email": email,
        "otp": otp,
        "new_password": "NewStaffPassword123!",
    }

    first_activation = client.post(
        "/api/staff/activation/verify",
        json=activation_payload,
    )

    assert first_activation.status_code == 200

    second_activation = client.post(
        "/api/staff/activation/verify",
        json=activation_payload,
    )

    assert second_activation.status_code == 400

def test_patient_authentication_events_are_audited(client, monkeypatch):
    from app.database import SessionLocal
    from app.models import AuditLog
    from sqlalchemy import select

    issued_codes = []

    monkeypatch.setattr(
        auth_module,
        "send_email_otp",
        lambda email, otp, purpose: issued_codes.append((email, otp, purpose)),
    )

    email = "audit-patient@example.com"

    # Register and verify email.
    response = client.post(
        "/api/register",
        json={
            "name": "Audit Patient",
            "email": email,
            "password": "AuditPassword123!",
        },
    )
    assert response.status_code == 202

    otp = issued_codes[-1][1]

    response = client.post(
        "/api/verify-email",
        json={"email": email, "otp": otp},
    )
    assert response.status_code == 200

    # Successful login.
    response = client.post(
        "/api/login",
        json={"email": email, "password": "AuditPassword123!"},
    )
    assert response.status_code == 200

    token = response.json()["access_token"]

    # Failed login must not create a successful-login event.
    response = client.post(
        "/api/login",
        json={"email": email, "password": "WrongPassword123!"},
    )
    assert response.status_code == 401

    # Request and complete password reset.
    response = client.post(
        "/api/password/forgot",
        json={"email": email},
    )
    assert response.status_code == 202

    reset_otp = issued_codes[-1][1]

    response = client.post(
        "/api/password/reset",
        json={
            "email": email,
            "otp": reset_otp,
            "new_password": "NewAuditPassword123!",
        },
    )
    assert response.status_code == 200

    # Login with the new password and log out.
    response = client.post(
        "/api/login",
        json={"email": email, "password": "NewAuditPassword123!"},
    )
    assert response.status_code == 200

    new_token = response.json()["access_token"]

    response = client.post(
        "/api/logout",
        headers={"Authorization": f"Bearer {new_token}"},
    )
    assert response.status_code == 200

    # Inspect persisted audit records.
    with SessionLocal() as db:
        records = db.scalars(
            select(AuditLog).order_by(AuditLog.id)
        ).all()

        actions = [record.action for record in records]

    assert actions.count("email_verified") == 1
    assert actions.count("login_success") == 2
    assert actions.count("password_reset") == 1
    assert actions.count("logout_success") == 1

    assert "failed_login" not in actions

def test_staff_activation_is_audited(client, monkeypatch):
    from app.database import SessionLocal
    from app.models import User, AuditLog
    from app.security import hash_password
    from sqlalchemy import select

    issued_codes = []

    monkeypatch.setattr(
        auth_module,
        "send_email_otp",
        lambda email, otp, purpose: issued_codes.append((email, otp, purpose)),
    )

    email = "audit-staff@example.com"

    with SessionLocal() as db:
        db.add(
            User(
                patient_uid="ALD-AUDITSTAFF01",
                name="Audit Staff",
                email=email,
                password_hash=hash_password("TemporaryPassword123!"),
                role="hospital_staff",
                email_verified=False,
                is_active=True,
            )
        )
        db.commit()

    response = client.post(
        "/api/staff/activation/request",
        json={"email": email},
    )
    assert response.status_code == 202
    assert issued_codes

    otp = issued_codes[-1][1]

    response = client.post(
        "/api/staff/activation/verify",
        json={
            "email": email,
            "otp": otp,
            "new_password": "ActivatedStaffPassword123!",
        },
    )
    assert response.status_code == 200

    with SessionLocal() as db:
        records = db.scalars(
            select(AuditLog).where(
                AuditLog.action == "staff_activated"
            )
        ).all()

        assert len(records) == 1
        assert records[0].resource_type == "user"


def test_session_revocation_events_are_audited(client):
    from app.database import SessionLocal
    from app.models import User, AuditLog
    from app.security import hash_password
    from sqlalchemy import select
    from app.models import SessionToken
    from app.security import hash_session_token

    email = "session-audit@example.com"

    with SessionLocal() as db:
        db.add(
            User(
                patient_uid="ALD-SESSIONAUDIT01",
                name="Session Audit User",
                email=email,
                password_hash=hash_password("SessionPassword123!"),
                role="patient",
                email_verified=True,
                is_active=True,
            )
        )
        db.commit()

    def login():
        response = client.post(
            "/api/login",
            json={
                "email": email,
                "password": "SessionPassword123!",
            },
        )
        assert response.status_code == 200
        return response.json()["access_token"]

    first_token = login()
    second_token = login()
    third_token = login()

    # Revoke one session using the second token.
    with SessionLocal() as db:
        second_session = db.scalar(
            select(SessionToken).where(
                SessionToken.token_hash == hash_session_token(second_token)
            )
        )
        assert second_session is not None
        second_session_id = second_session.id

    response = client.delete(
        f"/api/sessions/{second_session_id}",
        headers={"Authorization": f"Bearer {first_token}"},
    )
    assert response.status_code == 200

    # Revoke all other sessions using the first token.
    response = client.post(
        "/api/sessions/revoke-others",
        headers={"Authorization": f"Bearer {first_token}"},
    )
    assert response.status_code == 200

    # Current session remains active.
    response = client.get(
        "/api/me",
        headers={"Authorization": f"Bearer {first_token}"},
    )
    assert response.status_code == 200

    # Third session is revoked.
    response = client.get(
        "/api/me",
        headers={"Authorization": f"Bearer {third_token}"},
    )
    assert response.status_code == 401

    with SessionLocal() as db:
        actions = db.scalars(
            select(AuditLog.action).where(
                AuditLog.action.in_([
                    "session_revoked",
                    "sessions_revoked_others",
                ])
            )
        ).all()

    assert actions.count("session_revoked") == 1
    assert actions.count("sessions_revoked_others") == 1

