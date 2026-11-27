# AleDoc Hospital Finance System

## Scope

The finance subsystem provides hospital-scoped patient billing, receipts, department-level payment allocation, operational expense approval/payment, a double-entry journal, and hospital/department/patient financial summaries.

It is an accounting and workflow foundation for the development prototype. It is not a substitute for review by a qualified accountant, Nigerian tax adviser, payment provider, or hospital finance controller before production use.

## Monetary representation

- Currency is currently NGN only.
- All amounts are integer minor units: **1 naira = 100 kobo**.
- Do not submit floating-point naira values. For example, ₦1,250.00 is `125000` minor units.
- Invoice quantities are whole units in this release. Decimal quantities, multiple currencies, tax/VAT rules, credit notes, refunds, bank reconciliation and statutory reporting require a later reviewed extension.

## Accounting flow

### Patient invoice

An invoice is first created as `draft`. Each invoice line belongs to one department and may optionally reference a clinical module record from the same hospital, patient and department.

Issuing the invoice posts a balanced journal:

- Debit patient receivables (1100).
- Credit clinical service revenue (4000), tagged with the department for each line.

The invoice becomes `issued` and later `partially_paid` or `paid` as successful receipts are allocated.

### Patient receipt

A payment must be allocated to invoice lines. The allocation determines which department receives the corresponding collection in its finance dashboard. The hospital dashboard sums the same allocations; it does not create duplicate revenue entries.

A successful receipt posts:

- Debit cash and bank (1000), with each allocation tagged to its department.
- Credit patient receivables (1100).

Manual receipts are recorded by a hospital administrator, accountant, finance officer or cashier. Staff must verify cash, POS or bank-transfer settlement before recording it as successful.

### Paystack

Online payment initialization is available when `PAYSTACK_SECRET_KEY` is configured in the backend environment. The secret must never be exposed to the browser or committed to source control.

The backend sends the amount in kobo and a unique reference to Paystack. The payment remains pending until the webhook signature is verified and a `charge.success` event matches the stored amount and NGN currency. Webhook processing is idempotent through the payment state and unique journal source key.

Configure the Paystack webhook URL as:

`https://YOUR_API_HOST/api/finance/paystack/webhook`

Use HTTPS in deployment. Do not rely on the browser redirect as proof of payment. The webhook is the source of truth. A payment provider secret is not included in this source package.

### Hospital expenses

A department lead can submit an expense for their own department. Finance officers, accountants or hospital administrators can submit hospital-wide expenses, approve submissions and record payments. A submitter cannot approve or reject their own expense, and the approver cannot also record its payment.

Approval posts:

- Debit hospital operating expenses (5000), tagged with the department when applicable.
- Credit accounts payable (2000).

Payment posts:

- Debit accounts payable (2000).
- Credit cash and bank (1000).

Expense records may optionally reference a patient for internal cost analysis. This is a hospital cost, not automatically a patient charge. A patient owes only amounts included on an issued patient invoice.

## Standard accounts

| Code | Account | Type |
|---|---|---|
| 1000 | Cash and bank | Asset |
| 1100 | Patient receivables | Asset |
| 2000 | Accounts payable | Liability |
| 4000 | Clinical service revenue | Revenue |
| 5000 | Hospital operating expenses | Expense |

System accounts are created lazily on the first posting for a hospital. Journal entries are balanced in application code and journal lines are not editable through API endpoints. Corrections should be handled through controlled reversing entries in a later accounting extension, not silent edits/deletions.

## Access model

- `hospital_admin`: hospital-wide finance access.
- `finance_officer` and `accountant`: hospital-wide finance access when assigned to an active department in that hospital.
- `cashier`: receipt and invoice access when assigned to an active department; department dashboard access is limited to assigned departments.
- `department_lead`: department invoice/expense submission and own-department dashboard access.
- Other clinical staff do not automatically receive finance access.
- Patients can view only their own invoices, receipts and statements for the hospital to which they are actively linked.
- All staff access is constrained by active hospital membership, active department and hospital ownership. Cross-hospital references are constrained by composite foreign keys and request validation.

## Main endpoints

All hospital-scoped routes use `/api/hospitals/{hospital_id}/finance`.

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/invoices` | Create a draft patient invoice with department-tagged lines |
| GET | `/invoices` | List invoices within finance access scope |
| GET | `/invoices/{invoice_id}` | View an invoice if authorized |
| POST | `/invoices/{invoice_id}/issue` | Issue invoice and post receivable/revenue journal |
| GET | `/my-invoices` | Patient's own invoices |
| GET | `/my-statement` | Patient's own billing/payment statement |
| GET | `/my-payments` | Patient's own payment receipts |
| POST | `/payments/manual` | Record verified cash, bank-transfer or POS receipt |
| GET | `/payments` | List receipts within finance access scope |
| POST | `/invoices/{invoice_id}/paystack/initialize` | Initialize Paystack checkout |
| POST | `/expenses` | Submit departmental or hospital expense |
| GET | `/expenses` | List expenses within finance access scope |
| POST | `/expenses/{expense_id}/approve` | Approve submitted expense |
| POST | `/expenses/{expense_id}/reject` | Reject submitted expense |
| POST | `/expenses/{expense_id}/pay` | Record payment of approved expense |
| GET | `/dashboard` | Hospital-wide summary and department breakdown |
| GET | `/departments/{department_id}/dashboard` | Department-level financial summary |

Paystack webhook is `POST /api/finance/paystack/webhook`.

## Dashboard definitions

- `billed_minor`: issued patient invoice amounts.
- `collected_minor`: successful receipts allocated to the hospital or department.
- `outstanding_minor`: unpaid issued invoice balance.
- `approved_expenses_minor`: approved plus paid expenses (not submitted/rejected expenses).
- `paid_expenses_minor`: expenses with a recorded outgoing payment.
- `patient_related_costs_minor`: approved/paid hospital costs optionally linked to a patient. These are not patient charges.
- `operating_expenses_minor`: approved expenses not linked to a patient.
- `net_cash_minor`: successful patient collections less paid expenses.

The figures are all-time totals in this release. Department totals use the same line-level discount allocation as invoice journal posting so department billed totals reconcile with the hospital total.

## Operational controls and known limitations

1. Manual cash, POS and bank receipts are only as reliable as the staff verification and source evidence entered by the cashier.
2. Paystack requires a real secret key, HTTPS deployment, a configured webhook and provider-side test/live mode review.
3. The prototype currently supports NGN, integer kobo, whole-unit invoice quantities, and a small standard chart of accounts.
4. Refunds, chargebacks, credit notes, deposits, insurance/third-party billing, split tenders, bank statement reconciliation, VAT/withholding tax, budgets, payroll, fixed assets, procurement purchase orders, period close and audited exports are not yet implemented.
5. No financial record should be silently deleted or overwritten. Future correction workflows must use reversing entries and approvals.
6. Before real deployment, validate accounting treatment, tax handling, receipt numbering, invoice legal requirements, payment reconciliation, segregation of duties, retention, audit, backups and access controls with qualified professionals.
