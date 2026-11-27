from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import datetime
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import (
    Department,
    FinanceAccount,
    FinanceExpense,
    FinanceInvoice,
    FinanceInvoiceItem,
    FinanceJournalEntry,
    FinanceJournalLine,
    FinancePayment,
    FinancePaymentAllocation,
    HospitalMembership,
    Notification,
    PatientHospitalLink,
    StaffDepartmentAssignment,
    User,
)
from app.permissions import require_hospital_membership, write_audit
from app.routers.auth import get_current_user
from app.schemas import (
    FinanceExpenseCreateRequest,
    FinanceExpensePaymentRequest,
    FinanceExpenseResponse,
    FinanceInvoiceCreateRequest,
    FinanceInvoiceResponse,
    FinanceManualPaymentCreateRequest,
    FinancePaystackInitializeRequest,
    FinancePaymentResponse,
)
from app.security import utcnow


router = APIRouter(tags=["hospital finance"])

FULL_FINANCE_ROLES = {"finance_officer", "accountant"}
CASHIER_ROLES = {"cashier"}
DEPARTMENT_FINANCE_ROLES = {"department_lead", "finance_officer", "accountant", "cashier"}
SYSTEM_ACCOUNTS = {
    "1000": ("Cash and bank", "asset"),
    "1100": ("Patient receivables", "asset"),
    "2000": ("Accounts payable", "liability"),
    "4000": ("Clinical service revenue", "revenue"),
    "5000": ("Hospital operating expenses", "expense"),
}


def _membership(db: Session, user: User, hospital_id: int) -> HospitalMembership:
    return require_hospital_membership(db, user, hospital_id)


def _assignments(db: Session, user: User, hospital_id: int) -> list[StaffDepartmentAssignment]:
    return db.scalars(
        select(StaffDepartmentAssignment)
        .join(Department, Department.id == StaffDepartmentAssignment.department_id)
        .where(
            StaffDepartmentAssignment.user_id == user.id,
            StaffDepartmentAssignment.is_active.is_(True),
            Department.hospital_id == hospital_id,
            Department.is_active.is_(True),
        )
    ).all()


def _is_full_finance(db: Session, user: User, hospital_id: int, membership: HospitalMembership | None = None) -> bool:
    membership = membership or _membership(db, user, hospital_id)
    if membership.role == "hospital_admin":
        return True
    return any(a.role in FULL_FINANCE_ROLES for a in _assignments(db, user, hospital_id))


def _require_full_finance(db: Session, user: User, hospital_id: int) -> HospitalMembership:
    membership = _membership(db, user, hospital_id)
    if not _is_full_finance(db, user, hospital_id, membership):
        raise HTTPException(status_code=403, detail="Hospital-wide finance access is required.")
    return membership


def _require_cashier_or_full(db: Session, user: User, hospital_id: int) -> HospitalMembership:
    membership = _membership(db, user, hospital_id)
    if membership.role == "hospital_admin":
        return membership
    if not any(a.role in FULL_FINANCE_ROLES | CASHIER_ROLES for a in _assignments(db, user, hospital_id)):
        raise HTTPException(status_code=403, detail="Finance or cashier access is required.")
    return membership


def _require_department_finance(db: Session, user: User, hospital_id: int, department_id: int) -> HospitalMembership:
    membership = _membership(db, user, hospital_id)
    if membership.role == "hospital_admin" or _is_full_finance(db, user, hospital_id, membership):
        return membership
    allowed = db.scalar(
        select(StaffDepartmentAssignment.id)
        .join(Department, Department.id == StaffDepartmentAssignment.department_id)
        .where(
            StaffDepartmentAssignment.user_id == user.id,
            StaffDepartmentAssignment.department_id == department_id,
            StaffDepartmentAssignment.is_active.is_(True),
            StaffDepartmentAssignment.role.in_(DEPARTMENT_FINANCE_ROLES),
            Department.hospital_id == hospital_id,
            Department.is_active.is_(True),
        )
    )
    if allowed is None:
        raise HTTPException(status_code=403, detail="Department finance access is not permitted.")
    return membership


def _patient_link(db: Session, hospital_id: int, patient_link_id: int) -> tuple[PatientHospitalLink, User]:
    row = db.execute(
        select(PatientHospitalLink, User)
        .join(User, User.id == PatientHospitalLink.patient_id)
        .where(
            PatientHospitalLink.id == patient_link_id,
            PatientHospitalLink.hospital_id == hospital_id,
            PatientHospitalLink.status == "active",
            User.role == "patient",
            User.is_active.is_(True),
            User.email_verified.is_(True),
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Patient account not found in this hospital.")
    return row


def _ensure_accounts(db: Session, hospital_id: int) -> dict[str, FinanceAccount]:
    existing = {
        account.code: account
        for account in db.scalars(select(FinanceAccount).where(FinanceAccount.hospital_id == hospital_id)).all()
    }
    for code, (name, account_type) in SYSTEM_ACCOUNTS.items():
        if code not in existing:
            account = FinanceAccount(
                hospital_id=hospital_id,
                department_id=None,
                code=code,
                name=name,
                account_type=account_type,
                is_system=True,
                is_active=True,
            )
            db.add(account)
            existing[code] = account
    db.flush()
    return existing


def _post_journal(
    db: Session,
    *,
    hospital_id: int,
    actor_user_id: int,
    source_type: str,
    source_id: int,
    entry_type: str,
    reference: str,
    description: str,
    lines: list[dict[str, int | str | None]],
) -> FinanceJournalEntry:
    debit_total = sum(int(line.get("debit_minor", 0)) for line in lines)
    credit_total = sum(int(line.get("credit_minor", 0)) for line in lines)
    if debit_total <= 0 or debit_total != credit_total or len(lines) < 2:
        raise HTTPException(status_code=409, detail="The accounting entry is not balanced.")
    existing = db.scalar(
        select(FinanceJournalEntry).where(
            FinanceJournalEntry.hospital_id == hospital_id,
            FinanceJournalEntry.source_type == source_type,
            FinanceJournalEntry.source_id == source_id,
            FinanceJournalEntry.entry_type == entry_type,
        )
    )
    if existing is not None:
        return existing
    accounts = _ensure_accounts(db, hospital_id)
    entry = FinanceJournalEntry(
        hospital_id=hospital_id,
        source_type=source_type,
        source_id=source_id,
        entry_type=entry_type,
        reference=reference,
        description=description,
        posted_by_user_id=actor_user_id,
        posted_at=utcnow(),
    )
    db.add(entry)
    db.flush()
    for line in lines:
        account_code = str(line["account_code"])
        db.add(
            FinanceJournalLine(
                hospital_id=hospital_id,
                journal_entry_id=entry.id,
                account_id=accounts[account_code].id,
                department_id=line.get("department_id"),
                debit_minor=int(line.get("debit_minor", 0)),
                credit_minor=int(line.get("credit_minor", 0)),
                memo=str(line.get("memo", "")),
            )
        )
    return entry


def _invoice_items(db: Session, invoice: FinanceInvoice) -> list[FinanceInvoiceItem]:
    return db.scalars(
        select(FinanceInvoiceItem)
        .where(
            FinanceInvoiceItem.invoice_id == invoice.id,
            FinanceInvoiceItem.hospital_id == invoice.hospital_id,
        )
        .order_by(FinanceInvoiceItem.id)
    ).all()


def _paid_for_item(db: Session, hospital_id: int, item_id: int) -> int:
    value = db.scalar(
        select(func.coalesce(func.sum(FinancePaymentAllocation.amount_minor), 0))
        .join(FinancePayment, FinancePayment.id == FinancePaymentAllocation.payment_id)
        .where(
            FinancePaymentAllocation.hospital_id == hospital_id,
            FinancePaymentAllocation.invoice_item_id == item_id,
            FinancePayment.status == "succeeded",
        )
    )
    return int(value or 0)


def _invoice_paid(db: Session, invoice: FinanceInvoice) -> int:
    value = db.scalar(
        select(func.coalesce(func.sum(FinancePaymentAllocation.amount_minor), 0))
        .join(FinancePayment, FinancePayment.id == FinancePaymentAllocation.payment_id)
        .where(
            FinancePaymentAllocation.hospital_id == invoice.hospital_id,
            FinancePayment.invoice_id == invoice.id,
            FinancePayment.status == "succeeded",
        )
    )
    return int(value or 0)


def _invoice_response(db: Session, invoice: FinanceInvoice) -> dict[str, Any]:
    paid = _invoice_paid(db, invoice)
    items = _invoice_items(db, invoice)
    return {
        "id": invoice.id,
        "hospital_id": invoice.hospital_id,
        "patient_hospital_link_id": invoice.patient_hospital_link_id,
        "invoice_number": invoice.invoice_number,
        "currency": invoice.currency,
        "subtotal_minor": invoice.subtotal_minor,
        "discount_minor": invoice.discount_minor,
        "total_minor": invoice.total_minor,
        "paid_minor": paid,
        "balance_minor": max(invoice.total_minor - paid, 0),
        "status": invoice.status,
        "description": invoice.description,
        "issued_at": invoice.issued_at,
        "due_at": invoice.due_at,
        "created_at": invoice.created_at,
        "items": [
            {
                "id": item.id,
                "department_id": item.department_id,
                "clinical_module_record_id": item.clinical_module_record_id,
                "description": item.description,
                "quantity": item.quantity,
                "unit_price_minor": item.unit_price_minor,
                "line_total_minor": item.line_total_minor,
                "paid_minor": _paid_for_item(db, invoice.hospital_id, item.id),
            }
            for item in items
        ],
    }


def _update_invoice_status(db: Session, invoice: FinanceInvoice) -> None:
    paid = _invoice_paid(db, invoice)
    if paid >= invoice.total_minor:
        invoice.status = "paid"
    elif paid > 0:
        invoice.status = "partially_paid"
    else:
        invoice.status = "issued"


def _validate_and_add_allocations(
    db: Session,
    *,
    invoice: FinanceInvoice,
    payment: FinancePayment,
    allocations: list[Any],
    expected_amount: int,
) -> None:
    if sum(int(a.amount_minor) for a in allocations) != expected_amount:
        raise HTTPException(status_code=422, detail="Payment allocations must equal the payment amount.")
    seen: set[int] = set()
    for allocation in allocations:
        if allocation.invoice_item_id in seen:
            raise HTTPException(status_code=422, detail="An invoice item may appear only once in payment allocations.")
        seen.add(allocation.invoice_item_id)
        item = db.scalar(
            select(FinanceInvoiceItem).where(
                FinanceInvoiceItem.id == allocation.invoice_item_id,
                FinanceInvoiceItem.invoice_id == invoice.id,
                FinanceInvoiceItem.hospital_id == invoice.hospital_id,
            ).with_for_update()
        )
        if item is None:
            raise HTTPException(status_code=422, detail="A payment allocation references an invalid invoice item.")
        reserved = db.scalar(
            select(func.coalesce(func.sum(FinancePaymentAllocation.amount_minor), 0))
            .join(FinancePayment, FinancePayment.id == FinancePaymentAllocation.payment_id)
            .where(
                FinancePaymentAllocation.hospital_id == invoice.hospital_id,
                FinancePaymentAllocation.invoice_item_id == item.id,
                FinancePayment.status.in_(["pending", "succeeded"]),
            )
        )
        available = item.line_total_minor - int(reserved or 0)
        if allocation.amount_minor > available:
            raise HTTPException(status_code=409, detail="Payment allocation exceeds the unpaid balance of an invoice item.")
        db.add(
            FinancePaymentAllocation(
                hospital_id=invoice.hospital_id,
                payment_id=payment.id,
                invoice_item_id=item.id,
                department_id=item.department_id,
                amount_minor=allocation.amount_minor,
            )
        )


def _post_payment(db: Session, payment: FinancePayment, actor_user_id: int) -> None:
    allocations = db.scalars(
        select(FinancePaymentAllocation).where(
            FinancePaymentAllocation.payment_id == payment.id,
            FinancePaymentAllocation.hospital_id == payment.hospital_id,
        )
    ).all()
    amount = sum(a.amount_minor for a in allocations)
    if amount != payment.amount_minor:
        raise HTTPException(status_code=409, detail="Payment allocations do not reconcile with the receipt.")
    lines: list[dict[str, int | str | None]] = []
    for allocation in allocations:
        lines.append({
            "account_code": "1000",
            "department_id": allocation.department_id,
            "debit_minor": allocation.amount_minor,
            "credit_minor": 0,
            "memo": "Patient receipt allocated to department",
        })
    lines.append({
        "account_code": "1100",
        "department_id": None,
        "debit_minor": 0,
        "credit_minor": payment.amount_minor,
        "memo": "Patient receivable settled",
    })
    _post_journal(
        db,
        hospital_id=payment.hospital_id,
        actor_user_id=actor_user_id,
        source_type="payment",
        source_id=payment.id,
        entry_type="receipt",
        reference=payment.provider_reference,
        description="Patient payment received",
        lines=lines,
    )
    payment.status = "succeeded"
    payment.paid_at = utcnow()
    db.flush()
    invoice = db.scalar(
        select(FinanceInvoice).where(
            FinanceInvoice.id == payment.invoice_id,
            FinanceInvoice.hospital_id == payment.hospital_id,
        ).with_for_update()
    )
    if invoice is not None:
        _update_invoice_status(db, invoice)
        patient = db.scalar(
            select(PatientHospitalLink).where(
                PatientHospitalLink.id == payment.patient_hospital_link_id,
                PatientHospitalLink.hospital_id == payment.hospital_id,
            )
        )
        if patient is not None:
            db.add(Notification(
                recipient_user_id=patient.patient_id,
                hospital_id=payment.hospital_id,
                event_type="finance_payment_received",
                title="Payment received",
                message=f"Your payment for invoice {invoice.invoice_number} has been recorded.",
                resource_type="finance_invoice",
                resource_id=invoice.id,
            ))


def _can_view_invoice(db: Session, user: User, invoice: FinanceInvoice) -> bool:
    membership = db.scalar(
        select(HospitalMembership).where(
            HospitalMembership.user_id == user.id,
            HospitalMembership.hospital_id == invoice.hospital_id,
            HospitalMembership.is_active.is_(True),
        )
    )
    if membership is not None:
        if membership.role == "hospital_admin" or _is_full_finance(db, user, invoice.hospital_id, membership):
            return True
        if any(a.role in CASHIER_ROLES for a in _assignments(db, user, invoice.hospital_id)):
            return True
        departments = {a.department_id for a in _assignments(db, user, invoice.hospital_id) if a.role in DEPARTMENT_FINANCE_ROLES}
        return any(item.department_id in departments for item in _invoice_items(db, invoice))
    link = db.scalar(
        select(PatientHospitalLink).where(
            PatientHospitalLink.id == invoice.patient_hospital_link_id,
            PatientHospitalLink.hospital_id == invoice.hospital_id,
            PatientHospitalLink.patient_id == user.id,
            PatientHospitalLink.status == "active",
        )
    )
    return user.role == "patient" and user.is_active and user.email_verified and link is not None


@router.post(
    "/api/hospitals/{hospital_id}/finance/invoices",
    response_model=FinanceInvoiceResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_invoice(
    hospital_id: int,
    payload: FinanceInvoiceCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    membership = _membership(db, user, hospital_id)
    _patient_link(db, hospital_id, payload.patient_hospital_link_id)
    if not payload.items:
        raise HTTPException(status_code=422, detail="At least one invoice line is required.")
    department_ids = {item.department_id for item in payload.items}
    if membership.role != "hospital_admin" and not _is_full_finance(db, user, hospital_id, membership):
        assignments = {a.department_id: a.role for a in _assignments(db, user, hospital_id)}
        for department_id in department_ids:
            if assignments.get(department_id) not in (DEPARTMENT_FINANCE_ROLES | CASHIER_ROLES):
                raise HTTPException(status_code=403, detail="You may only bill services belonging to your assigned department.")
    subtotal = 0
    prepared: list[tuple[Any, int]] = []
    for item in payload.items:
        department = db.scalar(select(Department).where(
            Department.id == item.department_id,
            Department.hospital_id == hospital_id,
            Department.is_active.is_(True),
        ))
        if department is None:
            raise HTTPException(status_code=422, detail="An invoice department is invalid or inactive.")
        if item.clinical_module_record_id is not None:
            from app.models import ClinicalModuleRecord
            record = db.scalar(select(ClinicalModuleRecord).where(
                ClinicalModuleRecord.id == item.clinical_module_record_id,
                ClinicalModuleRecord.hospital_id == hospital_id,
                ClinicalModuleRecord.department_id == item.department_id,
                ClinicalModuleRecord.patient_hospital_link_id == payload.patient_hospital_link_id,
            ))
            if record is None:
                raise HTTPException(status_code=422, detail="The clinical record does not match this patient, hospital and department.")
        line_total = item.quantity * item.unit_price_minor
        if line_total > 2_000_000_000:
            raise HTTPException(status_code=422, detail="An invoice line exceeds the supported amount limit.")
        subtotal += line_total
        if subtotal > 2_000_000_000:
            raise HTTPException(status_code=422, detail="Invoice subtotal exceeds the supported amount limit.")
        prepared.append((item, line_total))
    if payload.discount_minor > subtotal:
        raise HTTPException(status_code=422, detail="Invoice discount cannot exceed the subtotal.")
    total = subtotal - payload.discount_minor
    if total <= 0:
        raise HTTPException(status_code=422, detail="Invoice total must be greater than zero.")
    invoice = FinanceInvoice(
        hospital_id=hospital_id,
        patient_hospital_link_id=payload.patient_hospital_link_id,
        invoice_number=f"ALD-{hospital_id}-{secrets.token_hex(5).upper()}",
        subtotal_minor=subtotal,
        discount_minor=payload.discount_minor,
        total_minor=total,
        status="draft",
        description=payload.description.strip(),
        created_by_user_id=user.id,
        due_at=payload.due_at,
    )
    db.add(invoice)
    try:
        db.flush()
        for item, line_total in prepared:
            db.add(FinanceInvoiceItem(
                hospital_id=hospital_id,
                invoice_id=invoice.id,
                department_id=item.department_id,
                clinical_module_record_id=item.clinical_module_record_id,
                description=item.description,
                quantity=item.quantity,
                unit_price_minor=item.unit_price_minor,
                line_total_minor=line_total,
            ))
        write_audit(db, actor_user_id=user.id, hospital_id=hospital_id, action="finance.invoice.create", resource_type="finance_invoice", resource_id=invoice.id)
        db.commit()
        db.refresh(invoice)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Invoice could not be created because of a data conflict.")
    return _invoice_response(db, invoice)


@router.post("/api/hospitals/{hospital_id}/finance/invoices/{invoice_id}/issue", response_model=FinanceInvoiceResponse)
def issue_invoice(
    hospital_id: int,
    invoice_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    membership = _membership(db, user, hospital_id)
    invoice = db.scalar(select(FinanceInvoice).where(
        FinanceInvoice.id == invoice_id,
        FinanceInvoice.hospital_id == hospital_id,
    ).with_for_update())
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found.")
    if invoice.status != "draft":
        raise HTTPException(status_code=409, detail="Only draft invoices can be issued.")
    if membership.role != "hospital_admin" and not _is_full_finance(db, user, hospital_id, membership):
        assignments = {a.department_id: a.role for a in _assignments(db, user, hospital_id)}
        if any(assignments.get(item.department_id) not in (DEPARTMENT_FINANCE_ROLES | CASHIER_ROLES) for item in _invoice_items(db, invoice)):
            raise HTTPException(status_code=403, detail="You cannot issue invoices for another department.")
    items = _invoice_items(db, invoice)
    subtotal = sum(item.line_total_minor for item in items)
    net_values = [item.line_total_minor * invoice.total_minor // subtotal for item in items]
    if net_values:
        net_values[-1] += invoice.total_minor - sum(net_values)
    lines: list[dict[str, int | str | None]] = [{
        "account_code": "1100", "department_id": None,
        "debit_minor": invoice.total_minor, "credit_minor": 0,
        "memo": "Patient invoice issued",
    }]
    for item, net_value in zip(items, net_values):
        if net_value:
            lines.append({
                "account_code": "4000", "department_id": item.department_id,
                "debit_minor": 0, "credit_minor": net_value,
                "memo": "Department service revenue",
            })
    _post_journal(db, hospital_id=hospital_id, actor_user_id=user.id, source_type="invoice", source_id=invoice.id, entry_type="issue", reference=invoice.invoice_number, description="Patient invoice issued", lines=lines)
    invoice.status = "issued"
    invoice.issued_by_user_id = user.id
    invoice.issued_at = utcnow()
    write_audit(db, actor_user_id=user.id, hospital_id=hospital_id, action="finance.invoice.issue", resource_type="finance_invoice", resource_id=invoice.id)
    db.commit()
    db.refresh(invoice)
    return _invoice_response(db, invoice)


@router.get("/api/hospitals/{hospital_id}/finance/invoices/{invoice_id}", response_model=FinanceInvoiceResponse)
def get_invoice(
    hospital_id: int,
    invoice_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    invoice = db.scalar(select(FinanceInvoice).where(
        FinanceInvoice.id == invoice_id,
        FinanceInvoice.hospital_id == hospital_id,
    ))
    if invoice is None or not _can_view_invoice(db, user, invoice):
        raise HTTPException(status_code=404, detail="Invoice not found.")
    write_audit(db, actor_user_id=user.id, hospital_id=hospital_id, action="finance.invoice.view", resource_type="finance_invoice", resource_id=invoice.id)
    db.commit()
    return _invoice_response(db, invoice)


@router.get("/api/hospitals/{hospital_id}/finance/my-invoices", response_model=list[FinanceInvoiceResponse])
def my_invoices(
    hospital_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "patient" or not user.is_active or not user.email_verified:
        raise HTTPException(status_code=403, detail="Patient account access is required.")
    link = db.scalar(select(PatientHospitalLink).where(
        PatientHospitalLink.patient_id == user.id,
        PatientHospitalLink.hospital_id == hospital_id,
        PatientHospitalLink.status == "active",
    ))
    if link is None:
        raise HTTPException(status_code=404, detail="Patient account not found in this hospital.")
    invoices = db.scalars(select(FinanceInvoice).where(
        FinanceInvoice.hospital_id == hospital_id,
        FinanceInvoice.patient_hospital_link_id == link.id,
        FinanceInvoice.status != "void",
    ).order_by(FinanceInvoice.created_at.desc())).all()
    write_audit(db, actor_user_id=user.id, hospital_id=hospital_id, action="finance.patient.invoices.list", resource_type="finance_invoice_search", resource_id=None)
    db.commit()
    return [_invoice_response(db, invoice) for invoice in invoices]


@router.post("/api/hospitals/{hospital_id}/finance/payments/manual", response_model=FinancePaymentResponse, status_code=status.HTTP_201_CREATED)
def record_manual_payment(
    hospital_id: int,
    payload: FinanceManualPaymentCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_cashier_or_full(db, user, hospital_id)
    invoice = db.scalar(select(FinanceInvoice).where(
        FinanceInvoice.id == payload.invoice_id,
        FinanceInvoice.hospital_id == hospital_id,
    ).with_for_update())
    if invoice is None or invoice.status not in {"issued", "partially_paid"}:
        raise HTTPException(status_code=404, detail="Open invoice not found.")
    if payload.amount_minor > invoice.total_minor - _invoice_paid(db, invoice):
        raise HTTPException(status_code=409, detail="Payment exceeds the outstanding invoice balance.")
    provider_reference = f"MANUAL-{secrets.token_hex(12).upper()}"
    payment = FinancePayment(
        hospital_id=hospital_id,
        invoice_id=invoice.id,
        patient_hospital_link_id=invoice.patient_hospital_link_id,
        provider="manual",
        payment_method=payload.payment_method,
        provider_reference=provider_reference,
        external_reference=payload.external_reference,
        amount_minor=payload.amount_minor,
        status="pending",
        recorded_by_user_id=user.id,
    )
    db.add(payment)
    db.flush()
    _validate_and_add_allocations(db, invoice=invoice, payment=payment, allocations=payload.allocations, expected_amount=payload.amount_minor)
    db.flush()
    _post_payment(db, payment, user.id)
    write_audit(db, actor_user_id=user.id, hospital_id=hospital_id, action="finance.payment.record", resource_type="finance_payment", resource_id=payment.id)
    db.commit()
    db.refresh(payment)
    return payment


@router.post("/api/hospitals/{hospital_id}/finance/invoices/{invoice_id}/paystack/initialize")
def initialize_paystack_payment(
    hospital_id: int,
    invoice_id: int,
    payload: FinancePaystackInitializeRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not settings.paystack_secret_key:
        raise HTTPException(status_code=503, detail="Online payments are not configured by this hospital.")
    invoice = db.scalar(select(FinanceInvoice).where(
        FinanceInvoice.id == invoice_id,
        FinanceInvoice.hospital_id == hospital_id,
    ).with_for_update())
    if invoice is None or invoice.status not in {"issued", "partially_paid"}:
        raise HTTPException(status_code=404, detail="Open invoice not found.")
    link, patient = _patient_link(db, hospital_id, invoice.patient_hospital_link_id)
    is_patient = user.role == "patient" and user.id == patient.id and user.is_active and user.email_verified
    if not is_patient:
        _require_cashier_or_full(db, user, hospital_id)
    if payload.amount_minor > invoice.total_minor - _invoice_paid(db, invoice):
        raise HTTPException(status_code=409, detail="Payment exceeds the outstanding invoice balance.")
    reference = f"ALD{hospital_id}{secrets.token_hex(12).upper()}"
    payment = FinancePayment(
        hospital_id=hospital_id,
        invoice_id=invoice.id,
        patient_hospital_link_id=link.id,
        provider="paystack",
        payment_method="paystack",
        provider_reference=reference,
        amount_minor=payload.amount_minor,
        status="pending",
        recorded_by_user_id=user.id,
    )
    db.add(payment)
    db.flush()
    _validate_and_add_allocations(db, invoice=invoice, payment=payment, allocations=payload.allocations, expected_amount=payload.amount_minor)
    db.commit()
    try:
        response = httpx.post(
            "https://api.paystack.co/transaction/initialize",
            headers={"Authorization": f"Bearer {settings.paystack_secret_key}"},
            json={
                "email": patient.email,
                "amount": payload.amount_minor,
                "currency": "NGN",
                "reference": reference,
                "metadata": {"aledoc_hospital_id": hospital_id, "aledoc_invoice_id": invoice.id},
            },
            timeout=15.0,
        )
        response.raise_for_status()
        result = response.json()
        if not result.get("status") or not result.get("data", {}).get("authorization_url"):
            raise ValueError("Invalid payment initialization response")
    except (httpx.HTTPError, ValueError, json.JSONDecodeError):
        payment.status = "failed"
        db.commit()
        raise HTTPException(status_code=502, detail="Payment provider could not initialize the transaction.")
    write_audit(db, actor_user_id=user.id, hospital_id=hospital_id, action="finance.payment.initialize", resource_type="finance_payment", resource_id=payment.id)
    db.commit()
    return {
        "payment_id": payment.id,
        "reference": reference,
        "authorization_url": result["data"]["authorization_url"],
        "access_code": result["data"].get("access_code"),
    }


@router.post("/api/finance/paystack/webhook")
async def paystack_webhook(
    request: Request,
    x_paystack_signature: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    secret = settings.paystack_secret_key
    body = await request.body()
    if not secret or not x_paystack_signature:
        raise HTTPException(status_code=401, detail="Invalid webhook signature.")
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha512).hexdigest()
    if not hmac.compare_digest(expected, x_paystack_signature):
        raise HTTPException(status_code=401, detail="Invalid webhook signature.")
    try:
        event = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid webhook payload.")
    event_type = event.get("event")
    data = event.get("data") or {}
    reference = data.get("reference")
    if not reference:
        return {"received": True}
    payment = db.scalar(select(FinancePayment).where(
        FinancePayment.provider == "paystack",
        FinancePayment.provider_reference == reference,
    ).with_for_update())
    if payment is None:
        return {"received": True}
    if event_type == "charge.success":
        if int(data.get("amount", -1)) != payment.amount_minor or data.get("currency") != "NGN":
            raise HTTPException(status_code=409, detail="Payment provider amount or currency does not match the invoice receipt.")
        if payment.status == "pending":
            _post_payment(db, payment, payment.recorded_by_user_id)
            write_audit(db, actor_user_id=payment.recorded_by_user_id, hospital_id=payment.hospital_id, action="finance.payment.webhook_success", resource_type="finance_payment", resource_id=payment.id)
            db.commit()
    elif event_type == "charge.failed" and payment.status == "pending":
        payment.status = "failed"
        db.commit()
    return {"received": True}


@router.post("/api/hospitals/{hospital_id}/finance/expenses", response_model=FinanceExpenseResponse, status_code=status.HTTP_201_CREATED)
def create_expense(
    hospital_id: int,
    payload: FinanceExpenseCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    membership = _membership(db, user, hospital_id)
    full_finance = _is_full_finance(db, user, hospital_id, membership)
    if payload.department_id is None and not full_finance:
        raise HTTPException(status_code=403, detail="Only hospital finance administrators may submit hospital-wide expenses.")
    if payload.department_id is not None and not full_finance:
        _require_department_finance(db, user, hospital_id, payload.department_id)
    if payload.patient_hospital_link_id is not None:
        _patient_link(db, hospital_id, payload.patient_hospital_link_id)
    expense = FinanceExpense(
        hospital_id=hospital_id,
        department_id=payload.department_id,
        patient_hospital_link_id=payload.patient_hospital_link_id,
        category=payload.category,
        description=payload.description,
        vendor=payload.vendor,
        amount_minor=payload.amount_minor,
        status="submitted",
        created_by_user_id=user.id,
        incurred_at=payload.incurred_at or utcnow(),
    )
    db.add(expense)
    db.flush()
    write_audit(db, actor_user_id=user.id, hospital_id=hospital_id, action="finance.expense.submit", resource_type="finance_expense", resource_id=expense.id)
    db.commit()
    db.refresh(expense)
    return expense


@router.post("/api/hospitals/{hospital_id}/finance/expenses/{expense_id}/approve", response_model=FinanceExpenseResponse)
def approve_expense(
    hospital_id: int,
    expense_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_full_finance(db, user, hospital_id)
    expense = db.scalar(select(FinanceExpense).where(
        FinanceExpense.id == expense_id,
        FinanceExpense.hospital_id == hospital_id,
    ).with_for_update())
    if expense is None:
        raise HTTPException(status_code=404, detail="Expense not found.")
    if expense.status != "submitted":
        raise HTTPException(status_code=409, detail="Only submitted expenses can be approved.")
    if expense.created_by_user_id == user.id:
        raise HTTPException(status_code=403, detail="A user cannot approve their own expense submission.")
    lines = [
        {"account_code": "5000", "department_id": expense.department_id, "debit_minor": expense.amount_minor, "credit_minor": 0, "memo": "Approved hospital expense"},
        {"account_code": "2000", "department_id": expense.department_id, "debit_minor": 0, "credit_minor": expense.amount_minor, "memo": "Accounts payable"},
    ]
    _post_journal(db, hospital_id=hospital_id, actor_user_id=user.id, source_type="expense", source_id=expense.id, entry_type="approval", reference=f"EXP-{expense.id}", description="Hospital expense approved", lines=lines)
    expense.status = "approved"
    expense.approved_by_user_id = user.id
    expense.approved_at = utcnow()
    write_audit(db, actor_user_id=user.id, hospital_id=hospital_id, action="finance.expense.approve", resource_type="finance_expense", resource_id=expense.id)
    db.commit()
    db.refresh(expense)
    return expense


@router.post("/api/hospitals/{hospital_id}/finance/expenses/{expense_id}/pay", response_model=FinanceExpenseResponse)
def pay_expense(
    hospital_id: int,
    expense_id: int,
    payload: FinanceExpensePaymentRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_full_finance(db, user, hospital_id)
    expense = db.scalar(select(FinanceExpense).where(
        FinanceExpense.id == expense_id,
        FinanceExpense.hospital_id == hospital_id,
    ).with_for_update())
    if expense is None:
        raise HTTPException(status_code=404, detail="Expense not found.")
    if expense.status != "approved":
        raise HTTPException(status_code=409, detail="Only approved expenses can be paid.")
    if expense.approved_by_user_id == user.id:
        raise HTTPException(status_code=403, detail="A different finance user must pay an approved expense.")
    lines = [
        {"account_code": "2000", "department_id": expense.department_id, "debit_minor": expense.amount_minor, "credit_minor": 0, "memo": "Accounts payable settled"},
        {"account_code": "1000", "department_id": expense.department_id, "debit_minor": 0, "credit_minor": expense.amount_minor, "memo": "Hospital expense payment"},
    ]
    _post_journal(db, hospital_id=hospital_id, actor_user_id=user.id, source_type="expense", source_id=expense.id, entry_type="payment", reference=payload.payment_reference, description="Hospital expense paid", lines=lines)
    expense.status = "paid"
    expense.payment_reference = payload.payment_reference
    expense.paid_by_user_id = user.id
    expense.paid_at = utcnow()
    write_audit(db, actor_user_id=user.id, hospital_id=hospital_id, action="finance.expense.pay", resource_type="finance_expense", resource_id=expense.id)
    db.commit()
    db.refresh(expense)
    return expense


@router.get("/api/hospitals/{hospital_id}/finance/expenses", response_model=list[FinanceExpenseResponse])
def list_expenses(
    hospital_id: int,
    department_id: int | None = Query(default=None, gt=0),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    membership = _membership(db, user, hospital_id)
    query = select(FinanceExpense).where(FinanceExpense.hospital_id == hospital_id)
    if _is_full_finance(db, user, hospital_id, membership):
        if department_id is not None:
            query = query.where(FinanceExpense.department_id == department_id)
    else:
        allowed_departments = {a.department_id for a in _assignments(db, user, hospital_id) if a.role in DEPARTMENT_FINANCE_ROLES}
        if department_id is not None and department_id not in allowed_departments:
            raise HTTPException(status_code=403, detail="Department finance access is not permitted.")
        if not allowed_departments:
            raise HTTPException(status_code=403, detail="Finance access is not permitted.")
        query = query.where(FinanceExpense.department_id.in_(allowed_departments))
    rows = db.scalars(query.order_by(FinanceExpense.created_at.desc()).offset(offset).limit(limit)).all()
    write_audit(db, actor_user_id=user.id, hospital_id=hospital_id, action="finance.expense.list", resource_type="finance_expense_search", resource_id=None)
    db.commit()
    return rows


def _dashboard_data(db: Session, hospital_id: int, department_id: int | None = None) -> dict[str, Any]:
    invoice_query = select(FinanceInvoice).where(
        FinanceInvoice.hospital_id == hospital_id,
        FinanceInvoice.status.in_(["issued", "partially_paid", "paid"]),
    )
    invoices = db.scalars(invoice_query).all()
    billed = 0
    outstanding = 0
    for invoice in invoices:
        items = _invoice_items(db, invoice)
        if department_id is None:
            billed += invoice.total_minor
            outstanding += max(invoice.total_minor - _invoice_paid(db, invoice), 0)
        else:
            # Use the same deterministic per-line discount allocation used when
            # the invoice journal is posted, so department totals reconcile.
            net_values = [
                item.line_total_minor * invoice.total_minor // invoice.subtotal_minor
                for item in items
            ] if invoice.subtotal_minor else [0 for _ in items]
            if net_values:
                net_values[-1] += invoice.total_minor - sum(net_values)
            net = sum(
                net_value for item, net_value in zip(items, net_values)
                if item.department_id == department_id
            )
            dept_paid = sum(
                int(db.scalar(
                    select(func.coalesce(func.sum(FinancePaymentAllocation.amount_minor), 0))
                    .join(FinancePayment, FinancePayment.id == FinancePaymentAllocation.payment_id)
                    .where(
                        FinancePaymentAllocation.invoice_item_id == item.id,
                        FinancePayment.status == "succeeded",
                    )
                ) or 0)
                for item in items if item.department_id == department_id
            )
            billed += net
            outstanding += max(net - dept_paid, 0)
    allocation_query = select(FinancePaymentAllocation, FinancePayment).join(
        FinancePayment, FinancePayment.id == FinancePaymentAllocation.payment_id
    ).where(
        FinancePaymentAllocation.hospital_id == hospital_id,
        FinancePayment.status == "succeeded",
    )
    if department_id is not None:
        allocation_query = allocation_query.where(FinancePaymentAllocation.department_id == department_id)
    collected = sum(a.amount_minor for a, _ in db.execute(allocation_query).all())
    expense_query = select(FinanceExpense).where(
        FinanceExpense.hospital_id == hospital_id,
        FinanceExpense.status.in_(["approved", "paid"]),
    )
    if department_id is not None:
        expense_query = expense_query.where(FinanceExpense.department_id == department_id)
    expenses = db.scalars(expense_query).all()
    approved_expenses = sum(e.amount_minor for e in expenses)
    paid_expenses = sum(e.amount_minor for e in expenses if e.status == "paid")
    patient_costs = sum(e.amount_minor for e in expenses if e.patient_hospital_link_id is not None)
    return {
        "hospital_id": hospital_id,
        "department_id": department_id,
        "currency": "NGN",
        "billed_minor": billed,
        "collected_minor": collected,
        "outstanding_minor": outstanding,
        "approved_expenses_minor": approved_expenses,
        "paid_expenses_minor": paid_expenses,
        "patient_related_costs_minor": patient_costs,
        "operating_expenses_minor": approved_expenses - patient_costs,
        "net_cash_minor": collected - paid_expenses,
    }


@router.get("/api/hospitals/{hospital_id}/finance/dashboard")
def hospital_finance_dashboard(
    hospital_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_full_finance(db, user, hospital_id)
    summary = _dashboard_data(db, hospital_id)
    departments = db.scalars(select(Department).where(
        Department.hospital_id == hospital_id,
        Department.is_active.is_(True),
    ).order_by(Department.name)).all()
    summary["departments"] = [
        {"department_id": department.id, "department_name": department.name, **_dashboard_data(db, hospital_id, department.id)}
        for department in departments
    ]
    write_audit(db, actor_user_id=user.id, hospital_id=hospital_id, action="finance.dashboard.view", resource_type="finance_dashboard", resource_id=None)
    db.commit()
    return summary


@router.get("/api/hospitals/{hospital_id}/finance/departments/{department_id}/dashboard")
def department_finance_dashboard(
    hospital_id: int,
    department_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_department_finance(db, user, hospital_id, department_id)
    result = _dashboard_data(db, hospital_id, department_id)
    department = db.scalar(select(Department).where(
        Department.id == department_id,
        Department.hospital_id == hospital_id,
    ))
    if department is None:
        raise HTTPException(status_code=404, detail="Department not found.")
    result["department_name"] = department.name
    write_audit(db, actor_user_id=user.id, hospital_id=hospital_id, action="finance.department_dashboard.view", resource_type="finance_department_dashboard", resource_id=department_id)
    db.commit()
    return result


@router.get("/api/hospitals/{hospital_id}/finance/my-statement")
def patient_financial_statement(
    hospital_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "patient" or not user.is_active or not user.email_verified:
        raise HTTPException(status_code=403, detail="Patient account access is required.")
    link = db.scalar(select(PatientHospitalLink).where(
        PatientHospitalLink.patient_id == user.id,
        PatientHospitalLink.hospital_id == hospital_id,
        PatientHospitalLink.status == "active",
    ))
    if link is None:
        raise HTTPException(status_code=404, detail="Patient account not found in this hospital.")
    invoices = db.scalars(select(FinanceInvoice).where(
        FinanceInvoice.hospital_id == hospital_id,
        FinanceInvoice.patient_hospital_link_id == link.id,
        FinanceInvoice.status != "void",
    ).order_by(FinanceInvoice.created_at)).all()
    statement = [_invoice_response(db, invoice) for invoice in invoices]
    total_billed = sum(i["total_minor"] for i in statement if i["status"] != "draft")
    total_paid = sum(i["paid_minor"] for i in statement)
    write_audit(db, actor_user_id=user.id, hospital_id=hospital_id, action="finance.patient.statement.view", resource_type="finance_patient_statement", resource_id=link.id)
    db.commit()
    return {
        "hospital_id": hospital_id,
        "patient_hospital_link_id": link.id,
        "patient_uid": user.patient_uid,
        "currency": "NGN",
        "total_billed_minor": total_billed,
        "total_paid_minor": total_paid,
        "outstanding_minor": max(total_billed - total_paid, 0),
        "invoices": statement,
    }


@router.get("/api/hospitals/{hospital_id}/finance/invoices", response_model=list[FinanceInvoiceResponse])
def list_invoices(
    hospital_id: int,
    department_id: int | None = Query(default=None, gt=0),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    membership = _membership(db, user, hospital_id)
    full = _is_full_finance(db, user, hospital_id, membership)
    assignments = _assignments(db, user, hospital_id)
    cashier = any(a.role in CASHIER_ROLES for a in assignments)
    allowed_departments = {a.department_id for a in assignments if a.role in DEPARTMENT_FINANCE_ROLES}
    query = select(FinanceInvoice).where(FinanceInvoice.hospital_id == hospital_id)
    if not full and not cashier:
        if not allowed_departments:
            raise HTTPException(status_code=403, detail="Finance access is not permitted.")
        visible_invoice_ids = select(FinanceInvoiceItem.invoice_id).where(
            FinanceInvoiceItem.hospital_id == hospital_id,
            FinanceInvoiceItem.department_id.in_(allowed_departments),
        )
        query = query.where(FinanceInvoice.id.in_(visible_invoice_ids))
    if department_id is not None:
        if not full and not cashier and department_id not in allowed_departments:
            raise HTTPException(status_code=403, detail="Department finance access is not permitted.")
        department_invoice_ids = select(FinanceInvoiceItem.invoice_id).where(
            FinanceInvoiceItem.hospital_id == hospital_id,
            FinanceInvoiceItem.department_id == department_id,
        )
        query = query.where(FinanceInvoice.id.in_(department_invoice_ids))
    if status_filter is not None:
        if status_filter not in {"draft", "issued", "partially_paid", "paid", "void"}:
            raise HTTPException(status_code=422, detail="Invalid invoice status.")
        query = query.where(FinanceInvoice.status == status_filter)
    rows = db.scalars(query.order_by(FinanceInvoice.created_at.desc()).offset(offset).limit(limit)).all()
    write_audit(db, actor_user_id=user.id, hospital_id=hospital_id, action="finance.invoice.list", resource_type="finance_invoice_search", resource_id=None)
    db.commit()
    return [_invoice_response(db, invoice) for invoice in rows]


@router.get("/api/hospitals/{hospital_id}/finance/payments", response_model=list[FinancePaymentResponse])
def list_payments(
    hospital_id: int,
    department_id: int | None = Query(default=None, gt=0),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    membership = _membership(db, user, hospital_id)
    full = _is_full_finance(db, user, hospital_id, membership)
    assignments = _assignments(db, user, hospital_id)
    cashier = any(a.role in CASHIER_ROLES for a in assignments)
    allowed_departments = {a.department_id for a in assignments if a.role in DEPARTMENT_FINANCE_ROLES}
    query = select(FinancePayment).where(FinancePayment.hospital_id == hospital_id)
    if not full and not cashier:
        if not allowed_departments:
            raise HTTPException(status_code=403, detail="Finance access is not permitted.")
        visible_payment_ids = select(FinancePaymentAllocation.payment_id).where(
            FinancePaymentAllocation.hospital_id == hospital_id,
            FinancePaymentAllocation.department_id.in_(allowed_departments),
        )
        query = query.where(FinancePayment.id.in_(visible_payment_ids))
    if department_id is not None:
        if not full and not cashier and department_id not in allowed_departments:
            raise HTTPException(status_code=403, detail="Department finance access is not permitted.")
        payment_ids = select(FinancePaymentAllocation.payment_id).where(
            FinancePaymentAllocation.hospital_id == hospital_id,
            FinancePaymentAllocation.department_id == department_id,
        )
        query = query.where(FinancePayment.id.in_(payment_ids))
    rows = db.scalars(query.order_by(FinancePayment.created_at.desc()).offset(offset).limit(limit)).all()
    write_audit(db, actor_user_id=user.id, hospital_id=hospital_id, action="finance.payment.list", resource_type="finance_payment_search", resource_id=None)
    db.commit()
    return rows


@router.get("/api/hospitals/{hospital_id}/finance/my-payments", response_model=list[FinancePaymentResponse])
def my_payments(
    hospital_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.role != "patient" or not user.is_active or not user.email_verified:
        raise HTTPException(status_code=403, detail="Patient account access is required.")
    link = db.scalar(select(PatientHospitalLink).where(
        PatientHospitalLink.patient_id == user.id,
        PatientHospitalLink.hospital_id == hospital_id,
        PatientHospitalLink.status == "active",
    ))
    if link is None:
        raise HTTPException(status_code=404, detail="Patient account not found in this hospital.")
    rows = db.scalars(select(FinancePayment).where(
        FinancePayment.hospital_id == hospital_id,
        FinancePayment.patient_hospital_link_id == link.id,
    ).order_by(FinancePayment.created_at.desc())).all()
    write_audit(db, actor_user_id=user.id, hospital_id=hospital_id, action="finance.patient.payments.list", resource_type="finance_payment_search", resource_id=None)
    db.commit()
    return rows


@router.post("/api/hospitals/{hospital_id}/finance/expenses/{expense_id}/reject", response_model=FinanceExpenseResponse)
def reject_expense(
    hospital_id: int,
    expense_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_full_finance(db, user, hospital_id)
    expense = db.scalar(select(FinanceExpense).where(
        FinanceExpense.id == expense_id,
        FinanceExpense.hospital_id == hospital_id,
    ).with_for_update())
    if expense is None:
        raise HTTPException(status_code=404, detail="Expense not found.")
    if expense.status != "submitted":
        raise HTTPException(status_code=409, detail="Only submitted expenses can be rejected.")
    if expense.created_by_user_id == user.id:
        raise HTTPException(status_code=403, detail="A user cannot reject their own expense submission.")
    expense.status = "rejected"
    expense.approved_by_user_id = user.id
    expense.approved_at = utcnow()
    write_audit(db, actor_user_id=user.id, hospital_id=hospital_id, action="finance.expense.reject", resource_type="finance_expense", resource_id=expense.id)
    db.commit()
    db.refresh(expense)
    return expense
