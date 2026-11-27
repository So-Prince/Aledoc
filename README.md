# AleDoc backend foundation — Stage 2

This is an overlay/update to the separate AleDoc backend foundation. Back up the current folder before applying it. It does not replace or modify the original prototype frontend/backend.

## Stage 2 additions

- Password-reset OTP by email. The API response does not disclose whether an email address belongs to an account.
- Password reset revokes every existing session for that account.
- Registration and password-reset OTPs are single-use; a newly issued code invalidates the previous unconsumed code.
- OTP expiry and attempt limits are enforced.
- Persistent login throttling using a database bucket keyed by a hash of the action, email and client IP.
- Session listing, single-session revocation, and revocation of all other sessions.
- SMTP delivery with TLS certificate verification; console OTP output remains development-only.
- Consistent UTC-naive timestamps for the current `DateTime(timezone=False)` schema.
- Automated tests for registration, login, password reset, session revocation and login throttling.

## Important limits

This remains a development foundation, not a production-ready clinical system. The database rate limiter is a basic shared-database control, not a substitute for a properly configured reverse-proxy/WAF rate limit. When running behind a proxy, configure trusted proxy handling at the ASGI server/proxy boundary; the app deliberately does not trust arbitrary `X-Forwarded-For` headers. The current startup table creation is for local development/testing only. Add and review Alembic migrations before shared environments. Do not use real patient data until security, privacy, clinical, legal and regulatory reviews are complete.

## Ubuntu installation / update

From the backend foundation folder:

```bash
cd ~/Startup_2/Alidoc/aledoc_backend_foundation

# Stop the running Uvicorn server with Ctrl+C first.
# Back up the current project before replacing files.
cp -a . ../aledoc_backend_foundation_backup_$(date +%Y%m%d_%H%M%S)
```

Extract the Stage 2 ZIP in a temporary folder, then copy its `app/`, `tests/`, `requirements.txt`, `.env.example`, `.gitignore`, and `README.md` into this backend folder. Do not overwrite your existing `.env` file.

Then run:

```bash
source .venv/bin/activate
pip install -r requirements.txt
```

If this is the first setup, create `.env` from `.env.example` and generate a secret:

```bash
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Put the generated value in `.env` as `SECRET_KEY=...`. Do not paste the secret into chat or commit `.env` to Git.

For local development, keep `APP_ENV=development` and `EMAIL_BACKEND=console`. OTPs will appear in the Uvicorn terminal. For actual email delivery, obtain SMTP host, port, username, password/app-password and sender address from your email provider, then set `EMAIL_BACKEND=smtp` and the matching `SMTP_*` values in `.env`. Do not share SMTP credentials here.

## Run tests

```bash
pytest -q
```

The tests use a separate `aledoc_stage2_test.db` file, not the development database.

## Start the API

```bash
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000/docs`.

## Authentication endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/register` | Request registration OTP |
| POST | `/api/verify-email` | Verify email and create account/session |
| POST | `/api/login` | Sign in; throttled after repeated attempts |
| POST | `/api/logout` | Revoke current bearer session |
| GET | `/api/me` | Return current account |
| POST | `/api/password/forgot` | Request password-reset OTP |
| POST | `/api/password/reset` | Set a new password and revoke all sessions |
| GET | `/api/sessions` | List account sessions |
| DELETE | `/api/sessions/{session_id}` | Revoke one of the account's sessions |
| POST | `/api/sessions/revoke-others` | Revoke all sessions except the current one |

### Password reset request

`POST /api/password/forgot`

```json
{"email":"patient@example.com"}
```

The response is intentionally generic. In development, check the backend terminal for the OTP.

### Complete password reset

`POST /api/password/reset`

```json
{
  "email":"patient@example.com",
  "otp":"123456",
  "new_password":"a-new-long-password"
}
```

After success, all existing sessions are revoked. The user must sign in again on each device.

## Existing database note

`Base.metadata.create_all()` creates newly added tables but does not alter existing tables. Stage 2 adds the `auth_rate_limits` table and does not intentionally rename or remove the Stage 1 tables. Before using any existing non-empty database, make a backup and verify the schema. Alembic migrations are still required before a shared or production environment.


cat > README.md <<'EOF'
# AleDoc Backend Foundation

AleDoc is a HealthTech application prototype for hospital-to-hospital
patient referrals, patient consent, hospital membership, and notifications.

The backend uses Python, FastAPI, SQLAlchemy, and Alembic.

> Development prototype only. This application has not been approved for
> clinical deployment. Do not use real patient data.

## 1. Current capabilities

### Authentication and accounts
- Email OTP registration and verification.
- Password hashing using Argon2.
- Email OTP password reset.
- Staff activation through an OTP workflow.
- Session listing and revocation.
- Persistent authentication rate limiting.
- Authentication audit events.

### Hospital workspaces
- Hospital creation through operator-controlled CLI provisioning.
- Hospital-scoped staff memberships and roles.
- Hospital membership management.
- Patient-to-hospital linking.
- Active membership and permission checks.

### Patient referrals
- Source hospital creates a referral for a linked patient.
- Patient reviews and consents to the referral.
- Destination hospital sees the referral only after consent.
- Destination hospital accepts or declines the referral.
- Accepted referrals establish a patient link with the destination hospital.

### Notifications and audit
- User-specific notifications.
- Notification read and read-all operations.
- Audit records for sensitive operations.
- Hospital and recipient visibility restrictions.

## 2. Security design

The backend is designed around hospital workspace isolation.

- Hospital membership is checked before protected hospital operations.
- Hospital roles determine permitted actions.
- Patients must be linked to a hospital before that hospital can
  access their hospital-scoped information.
- Destination hospitals cannot see referrals before patient consent.
- Notification access is restricted to the intended recipient.
- Session tokens are stored as hashes.
- OTPs are single-use, expire, and have attempt limits.
- Password reset and staff activation revoke existing sessions.
- Audit records should not contain patient clinical information.

These controls require further independent security review and testing
before any real-world deployment.

## 3. Project structure

```text
aledoc_backend_foundation/
├── app/
├── migrations/
├── scripts/
│   ├── backup_database.py
│   └── verify_restore.py
├── tests/
├── alembic.ini
├── requirements.txt
├── .env.example
├── .gitignore
└── README.md
```

## 4. Database backup and recovery

### Create a backup

Run from the project root:

```bash
python scripts/backup_database.py
```

The script creates a timestamped backup in `local_backups/` and checks database integrity.

### Verify a backup

Use the latest backup and a new restore filename:

```bash
BACKUP_FILE="$(ls -t local_backups/aledoc_backup_*.db | head -n 1)"
python scripts/verify_restore.py --source "$BACKUP_FILE" --target "local_backups/restore_test_$(date +%Y%m%d_%H%M%S).db"
```

The restore test checks database integrity, foreign keys, table names, and record counts. A successful test displays `RESTORE TEST PASSED`.

### Backup precautions

- Keep backups out of Git.
- Restrict access to backup files because they contain sensitive application data.
- Keep a copy in separate, secure storage.
- Never restore over the active database during a test.
- Test recovery periodically.

These scripts support development recovery testing. They are not a complete production disaster-recovery system.


## Department clinical modules

The backend now registers the nine department module APIs under:

`/api/hospitals/{hospital_id}/clinical-modules/{module_code}`

Supported module codes are `doctors`, `nursing`, `laboratory`, `pharmacy`, `radiology`, `blood_bank`, `physiotherapy`, `theatre`, and `emergency`.

See `docs/clinical_modules.md` for module record types, required detail keys, endpoint examples, role rules, workflow transitions, and the current prototype limitations.

New migration: `b81e2f4c9a71` (after `7a2e91c4b630`).

This migration is forward-only. Do not downgrade it or remove clinical data. This is a development prototype, not approved for live clinical use.

## Hospital finance subsystem

See [`docs/finance_system.md`](docs/finance_system.md) for the hospital finance architecture, accounting flows, role permissions, API endpoints, Paystack setup, dashboard definitions and current limitations.
