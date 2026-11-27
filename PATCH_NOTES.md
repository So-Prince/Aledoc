# AleDoc hospital workspace frontend patch

This patch is based on the AleDoc source archive supplied for review.

## Files changed

- `aledoc-frontend/src/app/api/hospitals/[...path]/route.ts`
  - Adds explicit allowlisted proxy routes for patient links, MRN/medical-record lookup,
    departments and assignments, encounters, clinical modules, service-request
    configuration and operations, and finance.
- `aledoc-frontend/src/app/hospital/hospital-client.tsx`
  - Replaces the hospital overview/notification-only screen with API-connected
    workspaces for patients, referrals, departments/staff, clinical operations,
    service requests, finance, and notifications.
- `aledoc-frontend/src/app/globals.css`
  - Appends styles for the new forms, lists, details, and responsive layout.

No backend files or database migrations are changed by this patch.

## Apply safely on Ubuntu

First stop the Next.js development server with `Ctrl+C`.

```bash
cd ~/Startup_2/Alidoc

BACKUP_DIR="backups/frontend_before_workspace_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$BACKUP_DIR"

cp aledoc-frontend/src/app/api/hospitals/'[...path]'/route.ts "$BACKUP_DIR/hospital-proxy-route.ts"
cp aledoc-frontend/src/app/hospital/hospital-client.tsx "$BACKUP_DIR/hospital-client.tsx"
cp aledoc-frontend/src/app/globals.css "$BACKUP_DIR/globals.css"
```

Assuming this archive is in `~/Downloads`:

```bash
tar -xzf ~/Downloads/aledoc-workspace-implementation.tar.gz -C ~/Startup_2/Alidoc
```

Then validate the frontend:

```bash
cd ~/Startup_2/Alidoc/aledoc-frontend

npx eslint   'src/app/api/hospitals/[...path]/route.ts'   src/app/hospital/hospital-client.tsx

npm run build
```

If both commands pass, start the application:

```bash
npm run dev
```

Open `http://localhost:3000` and sign in using a verified `hospital_staff` account
with an active hospital membership. Patient accounts should continue to use `/dashboard`.

## Important usage notes

- The API remains the security boundary. The UI does not grant permissions.
  A `403` response means the signed-in staff member does not have the required
  hospital membership, department assignment, or configured permission.
- The "Add existing staff" form links an already verified `hospital_staff`
  account. It does not create or activate a new staff account. Use the backend
  CLI provisioning and email OTP activation flow for new staff.
- Referral creation requires a patient UID and a different destination hospital.
  The receiving hospital only sees the incoming referral after patient consent.
- Clinical records and notes should be tested with synthetic data only.
  This prototype is not approved for real clinical use.
- Finance amounts entered as NGN are converted to kobo. The advanced invoice,
  payment, and Paystack forms accept JSON allocations/line items using the
  backend schema field names. Paystack requires a server-side secret configured
  privately; do not put it in frontend code or share it in chat.
- No migration is required for these frontend changes. The backend database
  must already be at the intended Alembic head and the API must be running.

## Verification limitation

The two changed TypeScript files were syntax-transpiled successfully during
preparation. A full Next.js build, ESLint run, live API integration test, and
role/tenant-isolation test must still be run on your Ubuntu project because
this review environment does not contain your local `.env`, PostgreSQL data,
or installed `node_modules`.
