# AleDoc — Healthcare Coordination Prototype

AleDoc is a healthcare software prototype exploring digital workflows for patient records, referrals, hospital coordination, and related services.

## Project status
This repository contains an evolving prototype. It is intended for development, demonstration, and technical learning—not for production clinical use.

## Technology
The current repository includes a Python backend and a web frontend. The backend entry point currently provided at the repository root is `main.py`.

## Local development

Use a dedicated virtual environment:

    python3 -m venv .venv
    source .venv/bin/activate

Install the dependencies using the repository's dependency file:

    pip install -r requirement.txt

Start the development server:

    uvicorn main:app --reload

Open the local API documentation at:

    http://127.0.0.1:8000/docs

If you are working with the frontend, consult the package manifest and instructions in the `aledoc-frontend/` directory.

## Configuration
Configure secrets and environment-specific values outside source control. Do not commit API keys, payment credentials, database passwords, session secrets, SMTP credentials, or production environment files.

For local PostgreSQL development, set a valid `DATABASE_URL` in your local environment. Configure payment-provider credentials only in a secure environment variable store.

## Security and privacy

- Hospital staff registration is disabled unless `STAFF_KEY` is explicitly configured. Use a long, randomly generated value and never commit it.
- Chat history is scoped to the authenticated user's hospital. Accounts without a hospital association can only read their own chat messages.
- Use the exact `Bearer <token>` authorization scheme for authenticated API requests.


- Do not use real patient data in this prototype.
- Use synthetic test data only.
- Keep database files, backups, archives, logs, and credentials out of Git.
- Review authentication, authorisation, tenant isolation, input validation, and audit logging before any shared deployment.
- Conduct privacy, clinical, legal, and regulatory review before any real-world healthcare pilot.
- A successful local demo does not establish clinical safety or production readiness.

## Repository hygiene
Before making this repository public, review the complete Git history and remove any accidentally committed credentials or personal/health information. Adding a path to `.gitignore` does not remove files already tracked by Git.

## Development checklist
- [ ] Document installation for backend and frontend separately.
- [ ] Add automated tests for authentication, referrals, access control, and data isolation.
- [ ] Add database migrations and a reproducible test database.
- [ ] Add CI checks for tests, linting, and dependency security.
- [ ] Document API routes and role permissions.
- [ ] Complete security and privacy review before any real data is used.

## Author
Prince Ofuru Solomon — [GitHub](https://github.com/So-Prince) · [LinkedIn](https://linkedin.com/in/prince-ofuru-solomon)

*Prototype only. Not approved for diagnosis, treatment decisions, or live clinical operations.*
