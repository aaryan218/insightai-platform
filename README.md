# InsightAI

InsightAI is an analytics workbench built from a FastAPI backend, a React/Vite
frontend, and a separate machine-learning package. Current application flows
include account authentication, CSV/Excel dataset upload and persistence,
exploratory summaries, cleaning previews/versioning, and model training and
prediction. See [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) for what
has been verified and what remains incomplete; this repository is not yet
represented as production- or enterprise-ready.

## Repository layout

- `backend/` — FastAPI API and PostgreSQL data-access layer
- `frontend/` — React + Vite application
- `ml/` — ML package, models, and tests
- `docker/`, `infra/`, `terraform/`, `k8s/` — deployment and infrastructure files
- `docs/` — architecture, API, database, and deployment documentation
- `scripts/` — development and operations scripts
- `notebooks/` — exploratory analysis

## Local setup

See [docs/deployment/local_setup.md](docs/deployment/local_setup.md). The root
`docker-compose.yml` provides the local PostgreSQL, Redis, backend, and frontend
services. For a direct backend run, copy [.env.example](.env.example) to `.env`
and configure `DATABASE_URL` and `JWT_SECRET`. Do not use the development-only
Compose JWT secret outside local development.

For a single-host deployment template, see
[docs/deployment/production_deployment.md](docs/deployment/production_deployment.md)
and [docker/production.env.example](docker/production.env.example). That template
requires externally managed TLS, secrets, and tested backups; it is not a
high-availability deployment.

## Tests

Backend unit tests: `python -m pytest -q backend/tests/test_core.py`.
Frontend checks: run `npm run build` and `npm run lint` from `frontend/`.

## License

See [LICENSE](LICENSE).
