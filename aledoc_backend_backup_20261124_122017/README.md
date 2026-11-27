# AleDoc backend foundation (v2)

This is a separate backend foundation. It does **not** overwrite the currently running prototype.

## Features in this stage

- Patient registration with email OTP verification.
- Argon2id password hashing through `argon2-cffi`.
- Random bearer sessions stored as SHA-256 hashes, with expiry and logout revocation.
- Unique patient identifiers with 48 bits of random entropy.
- Hospital membership, patient-hospital links, referrals, notifications and audit-log database models.
- Development-only console OTP delivery; SMTP configuration for email delivery.

## Important limitations

This is Stage 1, not the complete AleDoc backend. Hospital administration, clinical records, consent workflows, referral endpoints, notifications, rate limiting at the edge, migrations, and automated security tests are subsequent stages. Do not deploy this as a clinical system or store real patient data.

## Ubuntu setup

Run from the extracted `aledoc_backend_foundation` directory:

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Copy the generated value into `SECRET_KEY` in `.env`, replacing `CHANGE_ME`.

For local testing, leave `EMAIL_BACKEND=console`. The OTP is printed in the backend terminal. This is strictly a development convenience, not a production delivery method.

Start the API:

```bash
uvicorn app.main:app --reload
```

Open:
- API health: http://127.0.0.1:8000/health
- Interactive API docs: http://127.0.0.1:8000/docs

## Test registration

1. `POST /api/register` with:
   ```json
   {"name":"Test Patient","email":"patient@example.com","password":"a-long-test-password"}
   ```
2. Copy the six-digit OTP from the terminal.
3. `POST /api/verify-email` with:
   ```json
   {"email":"patient@example.com","otp":"123456"}
   ```
4. Copy the returned `access_token`.
5. Use `Authorization: Bearer YOUR_TOKEN` for `/api/me`.
6. Call `POST /api/logout` with the same Authorization header to revoke the session.

The sample OTP in this README is illustrative only.

## Database

Local development uses `aledoc_v2.db`. PostgreSQL can be selected by setting `DATABASE_URL` in `.env`, for example:

```text
DATABASE_URL=postgresql+psycopg://aledoc_user:YOUR_PASSWORD@localhost:5432/aledoc
```

Do not use `Base.metadata.create_all()` as a schema migration strategy in production. Alembic migrations will be added before the pilot stage.
