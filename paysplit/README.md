# PaySplit API

Backend that splits an incoming salary into savings and beneficiary amounts using user-defined rules (fixed amount or percentage).

## Run it
    pip install fastapi uvicorn
    python3 -m uvicorn main:app
Open http://127.0.0.1:8000/docs for the interactive API documentation (OpenAPI spec at /openapi.json).

## Approach
- Money is stored as whole integers in kobo (smallest unit), never decimals, so nothing is lost to rounding.
- Split order: fixed amounts first, then percentages (rounded down). Any remainder goes to savings, so the parts always add up exactly to the income. Rules that exceed the income are rejected.
- Double-run protection: each pay cycle has a cycle_key (e.g. 2026-12) with a UNIQUE constraint on (user, cycle_key). The same cycle cannot be split twice.
- Append-only ledger: every movement is recorded as an entry; balances are the sum of entries.
- Authorization: every protected endpoint requires a Bearer token; users only see and change their own rules and records.
- KYC gate: money cannot move until the user is verified.

## Endpoints
POST /auth/signup, POST /auth/signin, POST /kyc/verify, POST/GET /rules, DELETE /rules/{id}, POST /payin, GET /balances, GET /transactions

## Try it (curl)
    curl -X POST http://127.0.0.1:8000/auth/signup -H "Content-Type: application/json" -d '{"email":"a@b.com","password":"password123"}'

## Mocked / not done (honest list)
- KYC is a mock endpoint, not a real provider.
- Pay-in is simulated by calling /payin; no real virtual account or bank transfers.
- No scheduler (manual trigger only; the cycle_key guard is what a scheduler would use).
- No emails or notifications, no password reset.
- Password hashing uses a fixed salt and tokens never expire. Both need fixing before real use.
- Wallet and beneficiary CRUD are covered only by rules.

## Tools
Python, FastAPI (automatic OpenAPI docs and validation), SQLite (zero setup, transactions and unique constraints). Chosen for speed under a tight time limit.
