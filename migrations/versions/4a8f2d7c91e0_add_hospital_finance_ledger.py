"""Add hospital finance, patient invoices, payments, expenses and ledger.

Revision ID: 4a8f2d7c91e0
Revises: b81e2f4c9a71
"""
from alembic import op
import sqlalchemy as sa

revision = "4a8f2d7c91e0"
down_revision = "b81e2f4c9a71"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "finance_accounts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("hospital_id", sa.Integer(), nullable=False),
        sa.Column("department_id", sa.Integer(), nullable=True),
        sa.Column("code", sa.String(20), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("account_type", sa.String(20), nullable=False),
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["hospital_id"], ["hospitals.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["department_id", "hospital_id"], ["departments.id", "departments.hospital_id"], name="fk_finance_account_department_hospital", ondelete="RESTRICT"),
        sa.UniqueConstraint("hospital_id", "code", name="uq_finance_account_hospital_code"),
        sa.UniqueConstraint("id", "hospital_id", name="uq_finance_account_id_hospital"),
        sa.CheckConstraint("account_type IN ('asset', 'liability', 'equity', 'revenue', 'expense')", name="ck_finance_account_type"),
    )
    op.create_index("ix_finance_accounts_hospital_id", "finance_accounts", ["hospital_id"])
    op.create_index("ix_finance_accounts_department_id", "finance_accounts", ["department_id"])

    op.create_table(
        "finance_invoices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("hospital_id", sa.Integer(), nullable=False),
        sa.Column("patient_hospital_link_id", sa.Integer(), nullable=False),
        sa.Column("invoice_number", sa.String(40), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="NGN"),
        sa.Column("subtotal_minor", sa.Integer(), nullable=False),
        sa.Column("discount_minor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_minor", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("description", sa.String(500), nullable=False, server_default=""),
        sa.Column("created_by_user_id", sa.Integer(), nullable=False),
        sa.Column("issued_by_user_id", sa.Integer(), nullable=True),
        sa.Column("issued_at", sa.DateTime(), nullable=True),
        sa.Column("due_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["hospital_id"], ["hospitals.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["patient_hospital_link_id", "hospital_id"], ["patient_hospital_links.id", "patient_hospital_links.hospital_id"], name="fk_finance_invoice_patient_hospital", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["issued_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("hospital_id", "invoice_number", name="uq_finance_invoice_number_hospital"),
        sa.UniqueConstraint("id", "hospital_id", name="uq_finance_invoice_id_hospital"),
        sa.CheckConstraint("subtotal_minor >= 0 AND total_minor >= 0", name="ck_finance_invoice_amounts_nonnegative"),
        sa.CheckConstraint("currency = 'NGN'", name="ck_finance_invoice_currency_ngn"),
        sa.CheckConstraint("status IN ('draft', 'issued', 'partially_paid', 'paid', 'void')", name="ck_finance_invoice_status"),
    )
    op.create_index("ix_finance_invoices_hospital_id", "finance_invoices", ["hospital_id"])
    op.create_index("ix_finance_invoices_patient_hospital_link_id", "finance_invoices", ["patient_hospital_link_id"])

    op.create_table(
        "finance_invoice_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("hospital_id", sa.Integer(), nullable=False),
        sa.Column("invoice_id", sa.Integer(), nullable=False),
        sa.Column("department_id", sa.Integer(), nullable=False),
        sa.Column("clinical_module_record_id", sa.Integer(), nullable=True),
        sa.Column("description", sa.String(240), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price_minor", sa.Integer(), nullable=False),
        sa.Column("line_total_minor", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["hospital_id"], ["hospitals.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["invoice_id", "hospital_id"], ["finance_invoices.id", "finance_invoices.hospital_id"], name="fk_finance_invoice_item_invoice_hospital", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["department_id", "hospital_id"], ["departments.id", "departments.hospital_id"], name="fk_finance_invoice_item_department_hospital", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["clinical_module_record_id", "hospital_id"], ["clinical_module_records.id", "clinical_module_records.hospital_id"], name="fk_finance_invoice_item_clinical_record_hospital", ondelete="RESTRICT"),
        sa.UniqueConstraint("id", "hospital_id", name="uq_finance_invoice_item_id_hospital"),
        sa.CheckConstraint("quantity > 0 AND unit_price_minor >= 0 AND line_total_minor >= 0", name="ck_finance_invoice_item_amounts"),
    )
    for column in ("hospital_id", "invoice_id", "department_id"):
        op.create_index(f"ix_finance_invoice_items_{column}", "finance_invoice_items", [column])

    op.create_table(
        "finance_payments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("hospital_id", sa.Integer(), nullable=False),
        sa.Column("invoice_id", sa.Integer(), nullable=False),
        sa.Column("patient_hospital_link_id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("payment_method", sa.String(30), nullable=False),
        sa.Column("provider_reference", sa.String(100), nullable=False),
        sa.Column("external_reference", sa.String(120), nullable=False, server_default=""),
        sa.Column("amount_minor", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="NGN"),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("recorded_by_user_id", sa.Integer(), nullable=True),
        sa.Column("paid_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["hospital_id"], ["hospitals.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["invoice_id", "hospital_id"], ["finance_invoices.id", "finance_invoices.hospital_id"], name="fk_finance_payment_invoice_hospital", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["patient_hospital_link_id", "hospital_id"], ["patient_hospital_links.id", "patient_hospital_links.hospital_id"], name="fk_finance_payment_patient_hospital", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["recorded_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("id", "hospital_id", name="uq_finance_payment_id_hospital"),
        sa.UniqueConstraint("provider", "provider_reference", name="uq_finance_payment_provider_reference"),
        sa.CheckConstraint("amount_minor > 0", name="ck_finance_payment_amount_positive"),
        sa.CheckConstraint("currency = 'NGN'", name="ck_finance_payment_currency_ngn"),
        sa.CheckConstraint("status IN ('pending', 'succeeded', 'failed')", name="ck_finance_payment_status"),
    )
    for column in ("hospital_id", "invoice_id", "patient_hospital_link_id"):
        op.create_index(f"ix_finance_payments_{column}", "finance_payments", [column])

    op.create_table(
        "finance_payment_allocations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("hospital_id", sa.Integer(), nullable=False),
        sa.Column("payment_id", sa.Integer(), nullable=False),
        sa.Column("invoice_item_id", sa.Integer(), nullable=False),
        sa.Column("department_id", sa.Integer(), nullable=False),
        sa.Column("amount_minor", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["hospital_id"], ["hospitals.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["payment_id", "hospital_id"], ["finance_payments.id", "finance_payments.hospital_id"], name="fk_finance_payment_allocation_payment_hospital", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["invoice_item_id", "hospital_id"], ["finance_invoice_items.id", "finance_invoice_items.hospital_id"], name="fk_finance_payment_allocation_item_hospital", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["department_id", "hospital_id"], ["departments.id", "departments.hospital_id"], name="fk_finance_payment_allocation_department_hospital", ondelete="RESTRICT"),
        sa.CheckConstraint("amount_minor > 0", name="ck_finance_payment_allocation_positive"),
    )
    for column in ("hospital_id", "payment_id", "invoice_item_id", "department_id"):
        op.create_index(f"ix_finance_payment_allocations_{column}", "finance_payment_allocations", [column])

    op.create_table(
        "finance_expenses",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("hospital_id", sa.Integer(), nullable=False),
        sa.Column("department_id", sa.Integer(), nullable=True),
        sa.Column("patient_hospital_link_id", sa.Integer(), nullable=True),
        sa.Column("category", sa.String(80), nullable=False),
        sa.Column("description", sa.String(500), nullable=False),
        sa.Column("vendor", sa.String(180), nullable=False, server_default=""),
        sa.Column("amount_minor", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="NGN"),
        sa.Column("status", sa.String(20), nullable=False, server_default="submitted"),
        sa.Column("payment_reference", sa.String(120), nullable=False, server_default=""),
        sa.Column("created_by_user_id", sa.Integer(), nullable=False),
        sa.Column("approved_by_user_id", sa.Integer(), nullable=True),
        sa.Column("paid_by_user_id", sa.Integer(), nullable=True),
        sa.Column("incurred_at", sa.DateTime(), nullable=False),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("paid_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["hospital_id"], ["hospitals.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["department_id", "hospital_id"], ["departments.id", "departments.hospital_id"], name="fk_finance_expense_department_hospital", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["patient_hospital_link_id", "hospital_id"], ["patient_hospital_links.id", "patient_hospital_links.hospital_id"], name="fk_finance_expense_patient_hospital", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["approved_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["paid_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("id", "hospital_id", name="uq_finance_expense_id_hospital"),
        sa.CheckConstraint("amount_minor > 0", name="ck_finance_expense_amount_positive"),
        sa.CheckConstraint("status IN ('submitted', 'approved', 'rejected', 'paid', 'void')", name="ck_finance_expense_status"),
    )
    for column in ("hospital_id", "department_id", "patient_hospital_link_id"):
        op.create_index(f"ix_finance_expenses_{column}", "finance_expenses", [column])

    op.create_table(
        "finance_journal_entries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("hospital_id", sa.Integer(), nullable=False),
        sa.Column("source_type", sa.String(30), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("entry_type", sa.String(40), nullable=False),
        sa.Column("reference", sa.String(100), nullable=False),
        sa.Column("description", sa.String(500), nullable=False),
        sa.Column("posted_by_user_id", sa.Integer(), nullable=False),
        sa.Column("posted_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["hospital_id"], ["hospitals.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["posted_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("hospital_id", "source_type", "source_id", "entry_type", name="uq_finance_journal_source_event"),
        sa.UniqueConstraint("id", "hospital_id", name="uq_finance_journal_id_hospital"),
    )
    op.create_index("ix_finance_journal_entries_hospital_id", "finance_journal_entries", ["hospital_id"])

    op.create_table(
        "finance_journal_lines",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("hospital_id", sa.Integer(), nullable=False),
        sa.Column("journal_entry_id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("department_id", sa.Integer(), nullable=True),
        sa.Column("debit_minor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("credit_minor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("memo", sa.String(240), nullable=False, server_default=""),
        sa.ForeignKeyConstraint(["hospital_id"], ["hospitals.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["journal_entry_id", "hospital_id"], ["finance_journal_entries.id", "finance_journal_entries.hospital_id"], name="fk_finance_journal_line_entry_hospital", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["account_id", "hospital_id"], ["finance_accounts.id", "finance_accounts.hospital_id"], name="fk_finance_journal_line_account_hospital", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["department_id", "hospital_id"], ["departments.id", "departments.hospital_id"], name="fk_finance_journal_line_department_hospital", ondelete="RESTRICT"),
        sa.CheckConstraint("debit_minor >= 0 AND credit_minor >= 0", name="ck_finance_journal_line_nonnegative"),
        sa.CheckConstraint("(debit_minor > 0 AND credit_minor = 0) OR (credit_minor > 0 AND debit_minor = 0)", name="ck_finance_journal_line_one_side"),
    )
    for column in ("hospital_id", "journal_entry_id", "account_id", "department_id"):
        op.create_index(f"ix_finance_journal_lines_{column}", "finance_journal_lines", [column])


def downgrade():
    op.drop_table("finance_journal_lines")
    op.drop_table("finance_journal_entries")
    op.drop_table("finance_expenses")
    op.drop_table("finance_payment_allocations")
    op.drop_table("finance_payments")
    op.drop_table("finance_invoice_items")
    op.drop_table("finance_invoices")
    op.drop_table("finance_accounts")
