# AleDoc — Healthcare Coordination Prototype

AleDoc is an evolving healthcare software prototype exploring patient records, referrals, hospital coordination, and related workflows.

> **Status:** Development and demonstration prototype only. It is not approved for diagnosis, treatment decisions, or live clinical operations. Use synthetic data only.

## Technology

- Backend: Python, FastAPI, SQLAlchemy
- API documentation: FastAPI OpenAPI/Swagger UI
- Frontend: web application source is maintained in the frontend-related project directories

The current root-level backend entry point is `main.py`.

## Backend setup (Ubuntu/Linux)

```bash
git clone https://github.com/So-Prince/Alidoc_Project.git
cd Alidoc_Project

python3 -m venv .venv
source .venv/bin/activate

python -m pip install --upgrade pip
pip install -r requirement.txt

uvicorn main:app --reload
```

Open the interactive API documentation at `http://127.0.0.1:8000/docs`.

## Configuration

Set environment-specific values in your local shell or deployment secret manager. Do not commit real credentials or local environment files.

- `STAFF_KEY`: required to enable staff registration; use a long, randomly generated value.
- `DATABASE_URL`: configure this for PostgreSQL or another supported SQLAlchemy database.
- Payment-provider credentials must be stored as secrets and configured only when payment integration is being tested.

Check the application source for the exact configuration names and defaults before deploying. The repository's `requirement.txt` is intentionally named in the singular.

## Security and privacy

- Staff registration remains disabled unless `STAFF_KEY` is configured.
- The chat endpoint includes hospital/user scoping, but this is not a complete tenant-isolation audit.
- Do not use real patient records, identifiers, or health information in development or demonstrations.
- Review every endpoint for authentication, authorisation, hospital-level data isolation, input validation, audit logging, and secure error handling.
- Complete privacy, clinical, legal, and applicable regulatory review before any real-world pilot.
- A successful local demo or passing unit tests do not establish clinical safety or production readiness.

## Repository hygiene

Local databases, backups, snapshots, archives, virtual environments, caches, logs, and credentials must remain outside Git. They are excluded by `.gitignore`. Use synthetic fixtures for tests.

Some runtime artefacts and a backup environment file were present in earlier commits. The current branch has been cleaned, but removing a file from the latest commit does **not** erase it from Git history. Review the complete history before public release. If the historical `.env` contained real credentials, rotate those credentials.

## Next engineering priorities

1. Add endpoint-level tests for patient, hospital, consultant, referral, and dashboard permissions.
2. Prove cross-hospital isolation with negative tests.
3. Add reproducible database migrations and a dedicated test database.
4. Document each API route, role, permission, and data owner.
5. Add dependency scanning and a security review before any pilot.

## Author

Prince Ofuru Solomon — [GitHub](https://github.com/So-Prince) · [LinkedIn](https://linkedin.com/in/prince-ofuru-solomon)
