# AleDoc prototype
pip install -r requirements.txt
uvicorn main:app --reload   # open http://localhost:8000  (API docs: /docs)
PostgreSQL: export DATABASE_URL=postgresql://user:pass@localhost/aledoc

## Config (environment variables)
STAFF_KEY=<secret for hospital staff sign-up>
PAYSTACK_SECRET=sk_test_...   # empty = simulated payments
APP_URL=https://your-domain   # Paystack returns users here
Paystack dashboard: set webhook URL to https://your-domain/api/paystack/webhook