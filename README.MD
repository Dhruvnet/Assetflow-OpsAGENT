# AssetFlow + Ops Agent

AssetFlow is an internal REST API for tracking physical company equipment checked out to and returned by employees. It is built with Django, Django REST Framework, PostgreSQL, Redis and Celery.

On top of it sits **Ops Agent**: an LLM agent that turns plain-language requests into a *plan*, shows a dry-run, and applies the plan only after a human approves. It reaches the API through MCP servers and is used from a command-line interface or a Slack bot.

**Status:** all tests pass (220 passed: `pytest inventory/ ops_agent/tests/`).

## Contents

1. [Prerequisites](#prerequisites)
2. [Setup](#setup)
3. [API reference](#api-reference)
4. [Background task](#background-task)
5. [Ops Agent](#ops-agent)
6. [Slack bot](#slack-bot)
7. [Evaluation](#evaluation)
8. [Running tests](#running-tests)
9. [Design notes](#design-notes)
10. [Known gaps](#known-gaps)
11. [Project structure](#project-structure)
12. [Appendix: running without Docker](#appendix-running-without-docker)

## Prerequisites

- Docker and Docker Compose
- Git

Nothing else is needed locally for the API. The agent and Slack bot run from a Python virtual environment, see the appendix.

## Setup

### 1. Clone and configure environment

```
git clone https://github.com/Dhruvnet/Quartermaster-mcp.git
cd Quartermaster-mcp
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

The agent and Slack bot need further variables (model API key, Slack tokens). Names are listed in `.env.example`. Never commit real values. A scan of the full git history found no Slack or Groq token strings, and only `.env.example` is tracked.

### 2. Start the stack

```
docker compose up --build
```

| Service | Role |
|---|---|
| `opsagent-web` | Django app via Gunicorn, port 8000 |
| `opsagent-db` | PostgreSQL 16, host port 5433 (container 5432) |
| `opsagent-redis` | Redis 7, host port 6380 (container 6379) |
| `opsagent-worker` | Celery worker |
| `opsagent-beat` | Celery Beat, runs `flag_overdue_checkouts` hourly |

**Troubleshooting: `password authentication failed`.** Postgres only applies `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` the first time it starts on an empty data volume. If you change them in `.env` later, wipe the volume (this deletes all data):

```
docker compose down -v
docker compose up --build
```

Then re-run migrate and a seed command.

### 3. Run migrations

```
docker compose exec opsagent-web python manage.py migrate
```

### 4. Seed data

Two seed commands exist.

**Demo data** (idempotent, safe to re-run):

```
docker compose exec opsagent-web python manage.py seed_demo_data
```

Creates 8 assets, 4 employees (EMP004 inactive), 5 checkouts (2 overdue, 2 returned on time, 1 returned late), and an API user: username `dhruv`, password `demo12345` (superuser, local use only).

**Evaluation data** (deterministic, destructive):

```
docker compose exec opsagent-web python manage.py seed_eval_data --reset
```

Deletes all assets, employees, checkouts and overdue notices, then creates 8 employees, 12 assets and 7 checkouts covering: duplicate first names (two Amits, two Riyas), an inactive employee, an employee at the 3-checkout limit (EMP004), overdue checkouts, a returned checkout, and an asset in maintenance. Auth users are kept. Without `--reset` it refuses to run on a non-empty database.

### 5. Authenticate

```
curl -X POST http://localhost:8000/api/v1/auth/login/ \
  -H "Content-Type: application/json" \
  -d '{"username": "dhruv", "password": "demo12345"}'
```

Returns `{"refresh": "...", "access": "..."}`. Send the access token on every request:

```
curl http://localhost:8000/api/v1/assets/ \
  -H "Authorization: Bearer <access_token>"
```

Access tokens last 60 minutes, refresh tokens 1 day:

```
curl -X POST http://localhost:8000/api/v1/auth/refresh/ \
  -H "Content-Type: application/json" \
  -d '{"refresh": "<refresh_token>"}'
```

Only `GET /api/v1/health/` is unauthenticated. Everything else returns 401 without a valid token. Authentication uses Django's `User` model with JWT (`djangorestframework-simplejwt`).

## API reference

Base path: `/api/v1/`

| Method & path | Auth | Notes |
|---|---|---|
| `POST /auth/login/` | No | Returns access + refresh tokens |
| `POST /auth/refresh/` | No | New access token from a refresh token |
| `GET /health/` | No | 200 when the DB is reachable, 503 otherwise |
| `POST /assets/` | Yes | Create an asset |
| `GET /assets/` | Yes | Paginated (20/page). Filters: `status`, `category`, `asset_tag` (exact). `?search=` is a partial match on name or tag |
| `GET /assets/{id}/` | Yes | Includes `current_holder`: null if none, else `{employee_code, full_name}` |
| `GET /employees/` | Yes | Paginated. `?search=` partial, case-insensitive match on name or code. Filter: `is_active`. Returns `employee_code`, `full_name`, `is_active` (no email) |
| `POST /checkouts/` | Yes | Body: `{asset_tag, employee_code, due_at, condition_note?}` |
| `POST /checkouts/{id}/return/` | Yes | Body: `{condition_note, needs_maintenance}` |
| `GET /employees/{employee_code}/summary/` | Yes | Lifetime count, currently held, currently overdue, mean hold duration (days) |
| `GET /employees/{employee_code}/checkouts/` | Yes | Full checkout history for one employee, including checkout ids |
| `GET /reports/overdue/` | Yes | Open overdue checkouts, most overdue first |
| `POST /plans/{plan_id}/approve/` | Yes | Body: `{approval_ref}`. Approval by a user other than the plan creator. Safe to call twice |

Plan propose and execute endpoints also live under `/plans/`. [TODO: confirm exact paths and bodies from `inventory/urls.py` and add rows here.]

### Business rules and status codes

| Rule | Status |
|---|---|
| Asset not `AVAILABLE` | 409 |
| Employee `is_active=False` | 400 |
| Employee already has 3 open checkouts | 409 |
| `due_at` not in the future, or more than 30 days out | 400 |
| Unknown `asset_tag` or `employee_code` | 404 |
| Returning an already-returned checkout | 409 |
| Executing a plan that is not approved | 409 |
| Approving a plan you created | 403 |

A checkout creates the `CheckOut` row and flips the asset to `CHECKED_OUT` inside one `transaction.atomic()` block, so a failure never leaves the asset half-updated.

**Concurrency:** `select_for_update()` locks the asset row, then the employee row, before any check. Two simultaneous checkouts of the same asset yield exactly one success and one 409. Two simultaneous checkouts for the same employee cannot exceed the 3-checkout limit. Covered by a real multi-threaded test (`test_concurrent_checkout_only_allows_one`).

## Background task

`flag_overdue_checkouts` finds every open, overdue checkout and creates an `OverdueNotice` dated today. It is idempotent: `get_or_create` on `(checkout, notice_date)` plus a unique constraint means at most one notice per checkout per day. Celery Beat runs it hourly.

Run it manually:

```
docker compose exec opsagent-web python manage.py shell -c "from inventory.tasks import flag_overdue_checkouts; flag_overdue_checkouts.delay()"
docker compose logs -f opsagent-worker
```

## Ops Agent

### How a change happens

1. The user asks in plain language, for example "check out the Dell laptop to Amit from engineering for a week".
2. The model reads data through tools and can only propose a change by calling `propose_plan`. It resolves names to codes first and may not use a code it never saw.
3. The server **dry-runs** the plan and returns what would happen. Nothing changes yet.
4. A human sees the dry-run with names (not only codes) and approves, rejects, or types feedback. Feedback sends the model back to revise.
5. After approval, the graph calls `execute_plan`. The server runs all operations in one transaction or none.

The model has no approve tool, and `execute_plan` is hidden from it. Only the graph can call it, and only after approval.

### What is and is not guaranteed

| Guarantee | Enforced by | Holds for any client |
|---|---|---|
| Only a proposed, unchanged, unexpired plan runs | AssetFlow | Yes |
| All operations apply or none | Database transaction | Yes |
| A plan runs at most once | Row lock | Yes |
| A plan runs only after approval by a different authenticated account than its creator | AssetFlow | Yes |
| The model cannot approve | No approve tool, `execute_plan` hidden from the model | Yes, for this agent |
| Only allowlisted Slack users can request or approve | Slack bot | No, bot only |
| A requester cannot approve their own request | **Not enforced** | No |
| The approver is a specific named human | The bot vouches and stores it as `approval_ref` | No, trust in the bot |

### Limits

- **Self-approval is possible in Slack.** A user with `can_approve` can approve a plan they requested. The server sees the plan creator as the agent service account and does not know which human asked. A version that blocks this exists on the branch `employee-admin-system`. It was shelved, not merged.
- **Identity is a claim.** The bot reports who approved. The server stores it but cannot verify it. Real enforcement needs per-user credentials.
- The bot and the MCP server read the same `.env`. Credential separation is by code, not by process.
- Threads and pending plans live in memory. A restart drops them.
- Reads are not scoped per user. The agent reads through admin tools, so a Slack user can ask about anyone's data. Only writes are gated.
- A failure at execute time ends the turn with "Nothing was changed". There is no automatic retry or replanning after it.
- The agent stops after a fixed number of steps and tells the user to rephrase.
- The local fine-tuned model is not safe to run unattended. See the evaluation.
- The Qwen base model is under the Qwen Research License (non-commercial).

### Running the agent

[TODO: add the exact CLI start command and the model switch (hosted Groq or local Ollama) after checking the entry point in `ops_agent/`.]

## Slack bot

The bot is a Slack app in socket mode. Users post requests in a channel and the bot answers in a thread. The approval card with Approve and Reject buttons appears in the same thread so other admins can see and click it.

- Allowed users come from `config/slack_users.yaml`. Each entry has `can_request` and `can_approve`.
- An unknown user gets "Not authorized" and nothing runs.
- A stale card (plan already approved, rejected or expired) is refused.
- Typing "yes" in the thread does not approve. Only the button does.
- One lock per thread, so a double click runs the plan once.
- Follow-ups inside a bot thread need no tag.

Setup:

1. Create the Slack app, enable socket mode, and add the bot and app tokens to `.env` (variable names are in `.env.example`).
2. Add your Slack member ids to `config/slack_users.yaml`. Copy a member id from the profile menu in Slack.
3. For a demo with approval, use at least two accounts, because the approver should not be the requester even though the bot does not stop it.
4. Start the bot [TODO: command from the repo or Render config].

Hosting: the Django app and the bot run as a single service on Render.

## Evaluation

The local model (Qwen 2.5 3B, QLoRA fine-tuned) was compared with a hosted model on 78 execution-based cases from 13 held-out templates. Result: **hosted 70/78 (90%), fine-tuned 48/78 (62%).** The 78 rows are about 6 near-duplicates per template, so the effective sample is about 13. No significance is claimed.

- Full results, limits and per-category table: [`data/summary_v2.md`](data/summary_v2.md)
- The eval is frozen at git tag `eval-v2-freeze`. It ran on the pre-approval contract, and the model never sees the approve endpoint.
- Run files are in `data/eval_v2/runs/`.
- Reproduction: check out the tag in a separate worktree and run the metrics module. [TODO: add the exact commands.]

The recovery and nudge features that may be added later are not part of this eval.

## Running tests

Django tests inside Docker:

```
docker compose exec opsagent-web pytest -v
```

Full suite from the project virtual environment (Django plus agent and Slack tests):

```
pytest inventory/ ops_agent/tests/ -q
```

**Current state: 220 passed.** All tests pass.

Coverage: checkout rules and status codes, real-thread concurrency, the return flow including duplicate-return rejection, employee summary values, the overdue report (including an item due exactly now), task idempotency, employee search, the asset_tag filter, seed determinism, server-side plan approval (creator cannot approve, unapproved execute is 409, idempotent approve), the agent graph, and the Slack session.

## Design notes

- Auth is Django `User` + JWT, separate from `Employee`. Employee is a business record (who physically holds an asset) with no login.
- `select_for_update()` is the only concurrency mechanism for checkout. No application-level locks or sleeps.
- Pagination is DRF `PageNumberPagination`, 20 per page.
- The demo user `dhruv` / `demo12345` is a superuser created by `seed_demo_data` for local convenience. Not a production credential.
- `GET /employees/` omits email so name lookups do not expose contact data.
- The agent writes only through plans. A plan is proposed, dry-run, approved, then executed. The model cannot skip a step.

## Known gaps

- `SECRET_KEY` in `.env.example` is a short placeholder, so simplejwt warns about key length in tests. Use a random 32+ byte secret outside local use.
- No rate limiting on login or elsewhere.
- No JWT refresh-token rotation or blacklist.
- Direct endpoints (`POST /checkouts/`, return) can be called by any authenticated user. Plan execution needs approval by a different staff account.
- Everything under [Limits](#limits) above.

## Project structure

```
.
├── config/                  # settings, urls, celery app, slack_users.yaml
├── inventory/
│   ├── models.py            # Asset, Employee, CheckOut, OverdueNotice, OperationPlan
│   ├── serializers/
│   ├── views/
│   ├── services/            # checkout, return and plan business logic
│   ├── tasks.py             # flag_overdue_checkouts
│   ├── management/commands/ # seed_demo_data, seed_eval_data
│   ├── migrations/
│   └── tests/
├── ops_agent/
│   ├── agent/               # LangGraph graph and state
│   ├── slack_bot/           # app.py, session.py
│   ├── eval/                # eval runner and metrics
│   ├── approval.py          # calls the approve endpoint
│   └── tests/
├── data/
│   ├── summary_v2.md        # eval results
│   └── eval_v2/runs/        # recorded run files
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
├── requirements-dev.txt
├── requirements-agent.txt
├── pytest.ini
└── manage.py
```

[TODO: add the MCP server modules and any other folders under `ops_agent/` that this tree misses.]

## Appendix: running without Docker

Requires Python 3.11+, PostgreSQL 16 and Redis (Redis only for Celery).

```
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pip install -r requirements-agent.txt
cp .env.example .env             # set POSTGRES_HOST=localhost, POSTGRES_PORT to your local Postgres
python manage.py migrate
pytest inventory/ ops_agent/tests/ -q
```