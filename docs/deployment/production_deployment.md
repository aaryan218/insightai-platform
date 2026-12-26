# Production deployment (single host)

This repository includes a **single-host Docker Compose deployment template**, not a managed or high-availability production platform. It is suitable for a portfolio deployment or a small controlled pilot after the host, TLS, backups, and security settings below have been configured. It is not designed for multiple backend replicas: dataset and model files currently use local Docker volumes.

## Architecture and prerequisites

- A maintained Linux host with Docker Engine and the Docker Compose plugin, patched regularly.
- A DNS name and an external TLS reverse proxy/load balancer (for example, a managed HTTPS ingress). Only the frontend is published, bound to `127.0.0.1`; do not expose the backend or PostgreSQL ports publicly.
- Three durable Docker volumes store PostgreSQL data, uploaded dataset files, and serialized model artifacts. Volumes are persistence, **not backups**.
- A long random JWT signing key, a unique PostgreSQL password, and a database connection URL stored in files outside the repository. The secret files must be readable by the container's non-root application UID (10001) as well as the Docker daemon, while host access remains restricted. Verify this with the actual host/container runtime. Use a proper cloud secrets manager instead of Compose file-backed secrets for a larger service.
- A cloud/host backup plan, disk monitoring, and a tested restore procedure before accepting data that matters.

## Configure and launch

1. Copy [docker/production.env.example](../../docker/production.env.example) to a protected location outside the repository. Set `POSTGRES_DB`, `POSTGRES_USER`, `CORS_ORIGINS` to the public origin such as `https://insight.example.com`, and the optional `APP_PORT`, `MAX_UPLOAD_SIZE_MB`, and `ACCESS_TOKEN_EXPIRE_MINUTES` values. Keep `MAX_UPLOAD_SIZE_MB` at or below 50 unless memory and proxy limits are deliberately reviewed.
2. Create three separate secret files outside the repository: a database password; a JWT secret with at least 32 cryptographically random characters; and a PostgreSQL URL of the form `postgresql://USER:PASSWORD@postgres:5432/DB`. URL-encode reserved characters in username/password. Never commit these files or paste secrets into logs/issues.
3. Set `DB_PASSWORD_FILE`, `JWT_SECRET_FILE`, and `DATABASE_URL_FILE` in the Compose interpolation environment to the corresponding **absolute paths**. The database password in the URL must match the database password file. Restrict host file permissions (for example, owner read-only).
4. Review the Compose configuration and build/deploy from the repository root with `docker compose --env-file /secure/path/app.env -f docker/docker-compose.prod.yml config`, then `up -d --build`. Verify the three services become healthy and that HTTPS access reaches the frontend and `/api/v1/health`.
5. Configure the external proxy to forward HTTPS traffic to the host’s loopback app port (`8080` by default), preserve the host and `X-Forwarded-Proto`, and impose request/body limits consistent with the application upload setting. Keep TLS termination in that trusted proxy; the Compose stack itself does not provide TLS.

The backend image applies Alembic migrations before starting the API. This is a single-instance boot strategy; for larger deployments, run migrations as a separately controlled release step. Do not run multiple application replicas with this local-volume design.

## Operations and data safety

- Confirm readiness using `/api/v1/ready`; liveness is `/api/v1/health`. Restrict access to the host and Docker socket.
- Back up PostgreSQL and **both artifact volumes** together. A metadata database restore without matching dataset/model artifacts is incomplete. Test restore on a separate host before relying on backups. Do not place unencrypted backups in the public web root.
- Rotate credentials deliberately. Rotating the JWT key invalidates active tokens. Change the database password in a maintenance window and update both the Postgres secret and the connection-URL secret consistently.
- Monitor disk space, CPU, memory, restart/health status, failed requests, database capacity, and backup completion. Configure external alert delivery; the repository's monitoring assets do not automatically create an operational service.
- Set `ENVIRONMENT=production`; production startup rejects a missing/short JWT secret. Configure the exact public browser origin in `CORS_ORIGINS` even though the included frontend proxy is same-origin.
- The app currently uses bearer tokens stored by the browser, has no token revocation, login/register rate limiting, user invitation/approval control, async job queue, shared object storage, or tested disaster-recovery automation. Do not expose it to sensitive or regulated data until those controls and an independent security review are completed.

## Release checklist

- [ ] Review the diff and remove test/customer datasets and generated model artifacts from version control.
- [ ] Build from a clean checkout and run backend tests, frontend build/lint, dependency/security scans, and API authorization tests.
- [ ] Confirm only TLS-protected traffic is public; database and backend ports remain private.
- [ ] Confirm secrets are outside source control and production JWT key length meets policy.
- [ ] Confirm Alembic migration succeeds against a fresh database and an upgrade fixture; take a backup before upgrades.
- [ ] Upload a test dataset, restart the stack, and verify dataset/model artifacts remain available.
- [ ] Perform a full database-plus-artifacts backup restore and document recovery time/results.
- [ ] Review privacy/retention terms before allowing other people to create accounts or upload data.
