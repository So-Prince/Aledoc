import os
import uuid

os.environ["APP_ENV"] = "test"
os.environ["SECRET_KEY"] = "test-only-secret-key-do-not-use-in-production-123456789"
os.environ["DATABASE_URL"] = "sqlite:///./aledoc_stage2_test.db"
os.environ["EMAIL_BACKEND"] = "console"

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database import Base, engine, SessionLocal
from app.main import app
from app.models import (
    Department,
    FinanceInvoice,
    FinanceInvoiceItem,
    FinanceJournalEntry,
    FinanceJournalLine,
    Hospital,
    HospitalMembership,
    PatientHospitalLink,
    SessionToken,
    StaffDepartmentAssignment,
    User,
)
from app.security import hash_password, create_session_token, hash_session_token, session_expiry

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
    db.add(SessionToken(user_id=user.id, token_hash=hash_session_token(token), expires_at=session_expiry()))
    return user, token


def headers(token):
    return {"Authorization": f"Bearer {token}"}


def setup_function():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def teardown_function():
    Base.metadata.drop_all(bind=engine)


def environment():
    db = SessionLocal()
    hospital = Hospital(name="Finance Test Hospital", area="Ilorin", is_active=True)
    db.add(hospital)
    db.flush()
    admin, admin_token = make_user(db, "finance-admin@example.com")
    cashier, cashier_token = make_user(db, "cashier@example.com")
    finance, finance_token = make_user(db, "finance-officer@example.com")
    patient, patient_token = make_user(db, "finance-patient@example.com", role="patient")
    db.add_all([
        HospitalMembership(user_id=admin.id, hospital_id=hospital.id, role="hospital_admin", is_active=True),
        HospitalMembership(user_id=cashier.id, hospital_id=hospital.id, role="staff", is_active=True),
        HospitalMembership(user_id=finance.id, hospital_id=hospital.id, role="staff", is_active=True),
    ])
    department = Department(hospital_id=hospital.id, name="Laboratory", description="", is_active=True)
    db.add(department)
    db.flush()
    db.add_all([
        StaffDepartmentAssignment(user_id=cashier.id, department_id=department.id, role="cashier", is_active=True),
        StaffDepartmentAssignment(user_id=finance.id, department_id=department.id, role="finance_officer", is_active=True),
    ])
    link = PatientHospitalLink(patient_id=patient.id, hospital_id=hospital.id, local_patient_id="LAB-001", status="active")
    db.add(link)
    db.commit()
    result = {
        "hospital_id": hospital.id,
        "department_id": department.id,
        "patient_link_id": link.id,
        "admin_token": admin_token,
        "cashier_token": cashier_token,
        "finance_token": finance_token,
        "patient_token": patient_token,
    }
    db.close()
    return result


def create_and_issue_invoice(env):
    response = client.post(
        f"/api/hospitals/{env['hospital_id']}/finance/invoices",
        headers=headers(env["admin_token"]),
        json={
            "patient_hospital_link_id": env["patient_link_id"],
            "description": "Laboratory services",
            "items": [
                {
                    "department_id": env["department_id"],
                    "description": "Full blood count",
                    "quantity": 1,
                    "unit_price_minor": 125000,
                },
                {
                    "department_id": env["department_id"],
                    "description": "Malaria parasite test",
                    "quantity": 1,
                    "unit_price_minor": 50000,
                },
            ],
        },
    )
    assert response.status_code == 201, response.text
    invoice = response.json()
    issued = client.post(
        f"/api/hospitals/{env['hospital_id']}/finance/invoices/{invoice['id']}/issue",
        headers=headers(env["admin_token"]),
    )
    assert issued.status_code == 200, issued.text
    return issued.json()


def test_invoice_payment_allocation_and_department_dashboard():
    env = environment()
    invoice = create_and_issue_invoice(env)
    assert invoice["total_minor"] == 175000

    payment = client.post(
        f"/api/hospitals/{env['hospital_id']}/finance/payments/manual",
        headers=headers(env["cashier_token"]),
        json={
            "invoice_id": invoice["id"],
            "amount_minor": 100000,
            "payment_method": "bank_transfer",
            "external_reference": "BANK-REF-001",
            "allocations": [{"invoice_item_id": invoice["items"][0]["id"], "amount_minor": 100000}],
        },
    )
    assert payment.status_code == 201, payment.text
    assert payment.json()["status"] == "succeeded"

    dashboard = client.get(
        f"/api/hospitals/{env['hospital_id']}/finance/departments/{env['department_id']}/dashboard",
        headers=headers(env["cashier_token"]),
    )
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()["billed_minor"] == 175000
    assert dashboard.json()["collected_minor"] == 100000
    assert dashboard.json()["outstanding_minor"] == 75000

    patient_statement = client.get(
        f"/api/hospitals/{env['hospital_id']}/finance/my-statement",
        headers=headers(env["patient_token"]),
    )
    assert patient_statement.status_code == 200, patient_statement.text
    assert patient_statement.json()["total_billed_minor"] == 175000
    assert patient_statement.json()["total_paid_minor"] == 100000
    assert patient_statement.json()["outstanding_minor"] == 75000


def test_department_payment_does_not_leak_to_another_hospital():
    env = environment()
    invoice = create_and_issue_invoice(env)
    db = SessionLocal()
    other = Hospital(name="Other Hospital", area="Ilorin", is_active=True)
    user, token = make_user(db, "other-hospital-admin@example.com")
    db.add(other)
    db.flush()
    db.add(HospitalMembership(user_id=user.id, hospital_id=other.id, role="hospital_admin", is_active=True))
    db.commit()
    other_hospital_id = other.id
    db.close()

    response = client.get(
        f"/api/hospitals/{other_hospital_id}/finance/invoices/{invoice['id']}",
        headers=headers(token),
    )
    assert response.status_code == 404


def test_expense_requires_separate_approval_and_records_outgoing_cash():
    env = environment()
    submitted = client.post(
        f"/api/hospitals/{env['hospital_id']}/finance/expenses",
        headers=headers(env["admin_token"]),
        json={
            "department_id": env["department_id"],
            "category": "Reagents",
            "description": "Laboratory reagent purchase",
            "vendor": "Test Supplier",
            "amount_minor": 30000,
        },
    )
    assert submitted.status_code == 201, submitted.text
    expense_id = submitted.json()["id"]

    self_approval = client.post(
        f"/api/hospitals/{env['hospital_id']}/finance/expenses/{expense_id}/approve",
        headers=headers(env["admin_token"]),
    )
    assert self_approval.status_code == 403

    approved = client.post(
        f"/api/hospitals/{env['hospital_id']}/finance/expenses/{expense_id}/approve",
        headers=headers(env["finance_token"]),
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"

    paid = client.post(
        f"/api/hospitals/{env['hospital_id']}/finance/expenses/{expense_id}/pay",
        headers=headers(env["admin_token"]),
        json={"payment_reference": "SUPPLIER-TRANSFER-001"},
    )
    assert paid.status_code == 200, paid.text
    assert paid.json()["status"] == "paid"

    dashboard = client.get(
        f"/api/hospitals/{env['hospital_id']}/finance/dashboard",
        headers=headers(env["finance_token"]),
    )
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()["approved_expenses_minor"] == 30000
    assert dashboard.json()["paid_expenses_minor"] == 30000


def test_journal_entries_are_balanced_and_department_attributed():
    env = environment()
    invoice = create_and_issue_invoice(env)
    db = SessionLocal()
    issue = db.scalar(select(FinanceJournalEntry).where(
        FinanceJournalEntry.hospital_id == env["hospital_id"],
        FinanceJournalEntry.source_type == "invoice",
        FinanceJournalEntry.source_id == invoice["id"],
        FinanceJournalEntry.entry_type == "issue",
    ))
    lines = db.scalars(select(FinanceJournalLine).where(FinanceJournalLine.journal_entry_id == issue.id)).all()
    assert sum(line.debit_minor for line in lines) == sum(line.credit_minor for line in lines)
    revenue = [line for line in lines if line.department_id == env["department_id"] and line.credit_minor > 0]
    assert sum(line.credit_minor for line in revenue) == invoice["total_minor"]
    db.close()


def test_paystack_webhook_verifies_signature_and_posts_receipt(monkeypatch):
    import hashlib
    import hmac
    import json
    from types import SimpleNamespace

    from app.config import settings
    import app.routers.finance as finance_router_module

    env = environment()
    invoice = create_and_issue_invoice(env)
    monkeypatch.setattr(settings, "paystack_secret_key", "test-paystack-secret")

    def fake_post(*args, **kwargs):
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "status": True,
                "data": {
                    "authorization_url": "https://checkout.example.test/pay",
                    "access_code": "test-access-code",
                },
            },
        )

    monkeypatch.setattr(finance_router_module.httpx, "post", fake_post)
    initialized = client.post(
        f"/api/hospitals/{env['hospital_id']}/finance/invoices/{invoice['id']}/paystack/initialize",
        headers=headers(env["patient_token"]),
        json={
            "amount_minor": 175000,
            "allocations": [
                {"invoice_item_id": invoice["items"][0]["id"], "amount_minor": 125000},
                {"invoice_item_id": invoice["items"][1]["id"], "amount_minor": 50000},
            ],
        },
    )
    assert initialized.status_code == 200, initialized.text
    reference = initialized.json()["reference"]

    event_body = json.dumps({
        "event": "charge.success",
        "data": {"reference": reference, "amount": 175000, "currency": "NGN"},
    }).encode()
    signature = hmac.new(b"test-paystack-secret", event_body, hashlib.sha512).hexdigest()
    webhook = client.post(
        "/api/finance/paystack/webhook",
        content=event_body,
        headers={"x-paystack-signature": signature, "content-type": "application/json"},
    )
    assert webhook.status_code == 200, webhook.text

    statement = client.get(
        f"/api/hospitals/{env['hospital_id']}/finance/my-statement",
        headers=headers(env["patient_token"]),
    )
    assert statement.status_code == 200
    assert statement.json()["total_paid_minor"] == 175000
