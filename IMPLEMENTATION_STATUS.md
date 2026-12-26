# Implementation Status

## Verified in the current repository

- Authentication uses Argon2 password hashing and expiring access JWTs. Production startup requires `JWT_SECRET`; the development configuration still has a development-only secret and must not be used in production.
- Dataset upload, owner-scoped listing/download/deletion, version history, and cleaning preview/apply endpoints are implemented. CSV/Excel uploads are size-limited; cleaning writes a new version while retaining the original.
- EDA and HTML reporting are available; boolean-column EDA handling and HTML escaping have regression coverage.
- Frontend includes dataset library and cleaning views; model selection uses the backend's catalog identifiers.
- Dataset and cleaning API flows were exercised against a temporary local server, including cleanup of the temporary account and dataset.
- `JWT_SECRET=test-secret ENVIRONMENT=development python3 -m pytest -q backend/tests/test_core.py`: **9 passed**. Backend `compileall` succeeded.
- Frontend `npm run build` succeeded. `npm run lint` completed with two React effect/state warnings in `DatasetLibrary.jsx` and `TrainPage.jsx`; no lint errors.
- The live local server on port 8000 was checked directly: both `POST /api/v1/eda` and legacy `POST /eda` reach authentication (401 without credentials), while `POST /api/v1/datasets` returns 404 because that running process predates dataset persistence. EDA now runs independently if saving fails, the client retries the legacy EDA route on a route 404, and the UI distinguishes saved datasets from session-only EDA while showing actionable errors. Saved datasets/versioning still require the updated backend. The separate verifier on port 8001 exposes the updated dataset and EDA routes. Frontend build succeeded; 9 backend tests passed.

## Not complete / not yet verified

- This is not a production- or enterprise-readiness claim. Request-time persistence still uses direct psycopg2 DAL methods, and startup schema creation remains; Alembic/SQLAlchemy scaffolding and the initial migration have not been verified against clean and existing databases.
- Session revocation/logout, rate limiting, complete RBAC/workspaces, async job execution, and production artifact integrity/version management remain open.
- MLflow/SHAP integration, assistant workflows, PDF exports, broader frontend/integration/security tests, and CI hardening remain open.
- Full Docker Compose startup and migration upgrade/rollback have not been validated in this implementation pass.

## Additional deployment hardening (December 2026)

- Added a single-host Compose deployment template with file-backed secrets, a private database network, persistent database/dataset/model volumes, health checks, resource limits, and non-root/read-only application containers. Added same-origin Nginx API routing and browser security headers.
- Production mode now requires a 32-character JWT secret (environment variable or mounted file) and does not auto-create the database schema; Alembic is the production schema entry point. PostgreSQL access uses a thread-safe connection pool for synchronous FastAPI handlers. Alembic supports a mounted database-URL secret file.
- Added backend/frontend CI and dependency-audit workflow definitions, deployment documentation, and a JWT secret-file regression test.
- Verified locally: backend test file **10 passed**; frontend production bundle built; production Compose config parsed successfully.
- Not verified: Docker images could not be built because the local Docker daemon was unavailable; no live database migration, container startup, TLS proxy, backup/restore, vulnerability scan, authorization/load test, or hosted deployment was performed.
- This remains a single-host deployment template, not a security certification or production-readiness claim. Browser tokens remain in localStorage, signup is open, rate limiting/revocation are absent, work is synchronous, and local artifact volumes require coordinated off-host backups.

## Resume here

Prioritize migration and persistence architecture verification, then auth lifecycle/rate limiting and automated cross-user authorization tests. Re-run backend tests, frontend build/lint, and clean-database migration checks after changes. Keep local secrets and existing model/data artifacts untouched.
