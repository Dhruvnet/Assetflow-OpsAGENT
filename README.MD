# AssetFlow

Internal REST API for tracking physical company equipment checked out to and
returned by employees. Built with Django, Django REST Framework, PostgreSQL,
Redis and Celery.

---

## Prerequisites

- Docker and Docker Compose
- Git

Nothing else is needed locally. For running without Docker, see the
[appendix](#appendix-running-without-docker).

---

## 1. Clone and configure environment

```bash
git clone https://github.com/Dhruvnet/AssetFlow.git
cd AssetFlow
cp .env.example .env
```

`.env.example` has working local defaults.

| Variable | Purpose |
|---|---|
| `DEBUG` | Django debug mode |
| `SECRET_KEY` | Django secret key. Change for anything beyond local use |
| `ALLOWED_HOSTS` | Comma-separated allowed hosts |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | Database credentials |
| `POSTGRES_HOST` / `POSTGRES_PORT` | Overridden to `opsagent-db` / `5432` inside Docker by `docker-compose.yml`; the `.env` values matter only outside Docker |
| `CELERY_BROKER_URL` / `CELERY_RESULT_BACKEND` | Redis connection. Overridden to `opsagent-redis` inside Docker |

---

## 2. Start the stack

```bash
docker compose up --build
```

| Service | Role |
|---|---|
| `opsagent-web` | Django app via Gunicorn, port `8000` |
| `opsagent-db` | PostgreSQL 16, host port `5433` (container `5432`) |
| `opsagent-redis` | Redis 7, host port `6380` (container `6379`) |
| `opsagent-worker` | Celery worker |
| `opsagent-beat` | Celery Beat, runs `flag_overdue_checkouts` hourly |

> **Troubleshooting: `password authentication failed`.** Postgres only
> applies `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` the first time
> it starts on an empty data volume. If you change them in `.env` later, wipe
> the volume (this deletes all data):
> ```bash
> docker compose down -v
> docker compose up --build
> ```
> Then re-run `migrate` and a seed command.

---

## 3. Run migrations

```bash
docker compose exec opsagent-web python manage.py migrate
```

---

## 4. Seed data

Two seed commands exist.

**Demo data** (idempotent, safe to re-run):

```bash
docker compose exec opsagent-web python manage.py seed_demo_data
```

Creates 8 assets, 4 employees (`EMP004` inactive), 5 checkouts (2 overdue,
2 returned on time, 1 returned late), and an API user: **username `dhruv`,
password `demo12345`** (superuser, local use only).

**Evaluation data** (deterministic, destructive):

```bash
docker compose exec opsagent-web python manage.py seed_eval_data --reset
```

Deletes all assets, employees, checkouts and overdue notices, then creates
8 employees, 12 assets and 7 checkouts covering: duplicate first names
(two Amits, two Riyas), an inactive employee, an employee at the
3-checkout limit (`EMP004`), overdue checkouts, a returned checkout, and an
asset in maintenance. Auth users are kept. Without `--reset` it refuses to
run on a non-empty database.

---

## 5. Authenticate

```bash
curl -X POST http://localhost:8000/api/v1/auth/login/ \
  -H "Content-Type: application/json" \
  -d '{"username": "dhruv", "password": "demo12345"}'
```

Returns `{"refresh": "...", "access": "..."}`. Send the access token on every
request:

```bash
curl http://localhost:8000/api/v1/assets/ \
  -H "Authorization: Bearer <access_token>"
```

Access tokens last 60 minutes, refresh tokens 1 day:

```bash
curl -X POST http://localhost:8000/api/v1/auth/refresh/ \
  -H "Content-Type: application/json" \
  -d '{"refresh": "<refresh_token>"}'
```

Only `GET /api/v1/health/` is unauthenticated. Everything else returns `401`
without a valid token. Authentication uses Django's `User` model with JWT
(`djangorestframework-simplejwt`).

---

## 6. API reference

Base path: `/api/v1/`

| Method & path | Auth | Notes |
|---|---|---|
| `POST /auth/login/` | No | Returns access + refresh tokens |
| `POST /auth/refresh/` | No | New access token from a refresh token |
| `GET /health/` | No | `200` when the DB is reachable, `503` otherwise |
| `POST /assets/` | Yes | Create an asset |
| `GET /assets/` | Yes | Paginated (20/page). Filters: `status`, `category`, `asset_tag` (exact). `?search=` is a partial match on name or tag |
| `GET /assets/{id}/` | Yes | Includes `current_holder`: `null` if none, else `{employee_code, full_name}` |
| `GET /employees/` | Yes | Paginated. `?search=` partial, case-insensitive match on name or code. Filter: `is_active`. Returns `employee_code`, `full_name`, `is_active` (no email) |
| `POST /checkouts/` | Yes | Body: `{asset_tag, employee_code, due_at, condition_note?}` |
| `POST /checkouts/{id}/return/` | Yes | Body: `{condition_note, needs_maintenance}` |
| `GET /employees/{employee_code}/summary/` | Yes | Lifetime count, currently held, currently overdue, mean hold duration (days) |
| `GET /employees/{employee_code}/checkouts/` | Yes | Full checkout history for one employee, including checkout ids |
| `GET /reports/overdue/` | Yes | Open overdue checkouts, most overdue first |

### Business rules and status codes

| Rule | Status |
|---|---|
| Asset not `AVAILABLE` | `409` |
| Employee `is_active=False` | `400` |
| Employee already has 3 open checkouts | `409` |
| `due_at` not in the future, or more than 30 days out | `400` |
| Unknown `asset_tag` or `employee_code` | `404` |
| Returning an already-returned checkout | `409` |

A checkout creates the `CheckOut` row and flips the asset to `CHECKED_OUT`
inside one `transaction.atomic()` block, so a failure never leaves the asset
half-updated.

Concurrency: `select_for_update()` locks the asset row, then the employee
row, before any check. Two simultaneous checkouts of the same asset yield
exactly one success and one `409`. Two simultaneous checkouts for the same
employee cannot exceed the 3-checkout limit. Covered by a real
multi-threaded test (`test_concurrent_checkout_only_allows_one`).

---

## 7. Background task

`flag_overdue_checkouts` finds every open, overdue checkout and creates an
`OverdueNotice` dated today. It is idempotent: `get_or_create` on
`(checkout, notice_date)` plus a unique constraint means at most one notice
per checkout per day. Celery Beat runs it hourly.

Run it manually:

```bash
docker compose exec opsagent-web python manage.py shell -c "from inventory.tasks import flag_overdue_checkouts; flag_overdue_checkouts.delay()"
docker compose logs -f opsagent-worker
```

---

## 8. Running tests

```bash
docker compose exec opsagent-web pytest -v
```

Current state: **47 passed.**

Coverage: checkout rules and status codes, real-thread concurrency, the
return flow including duplicate-return rejection, employee summary values,
the overdue report (including an item due exactly now), task idempotency,
employee search, the `asset_tag` filter, and seed determinism.

---

## 9. Design notes

- **Auth is Django `User` + JWT, separate from `Employee`.** `Employee` is a
  business record (who physically holds an asset) with no login.
- **`select_for_update()` is the only concurrency mechanism** for checkout.
  No application-level locks or sleeps.
- **Pagination** is DRF `PageNumberPagination`, 20 per page.
- **The demo user `dhruv` / `demo12345`** is a superuser created by
  `seed_demo_data` for local convenience. Not a production credential.
- **`GET /employees/` omits email** so name lookups do not expose contact data.

---

## 10. Known gaps

- `SECRET_KEY` in `.env.example` is a short placeholder, so simplejwt warns
  about key length in tests. Use a random 32+ byte secret outside local use.
- No rate limiting on login or elsewhere.
- No JWT refresh-token rotation or blacklist.
- Every authenticated user can do everything. There is no role separation.

---

## Appendix: running without Docker

Requires Python 3.11+, PostgreSQL 16 and Redis (Redis only for Celery).

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env             # set POSTGRES_HOST=localhost, POSTGRES_PORT to your local Postgres
python manage.py migrate
pytest
```

---

## Project structure

```text
.
├── config/                  # settings, urls, celery app
├── inventory/
│   ├── models.py            # Asset, Employee, CheckOut, OverdueNotice
│   ├── serializers/
│   ├── views/
│   ├── services/            # checkout and return business logic
│   ├── tasks.py             # flag_overdue_checkouts
│   ├── management/commands/ # seed_demo_data, seed_eval_data
│   ├── migrations/
│   └── tests/
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
├── requirements-dev.txt
├── pytest.ini
└── manage.py
```