# AssetFlow + Ops Agent

AssetFlow is an internal REST API for tracking physical company equipment checked out to and returned by employees. It is built with Django, Django REST Framework, PostgreSQL, Redis and Celery.

On top of it sits Ops Agent: an LLM agent that turns plain-language requests into a plan, shows a dry-run, and applies the plan only after a human approves. It reaches the API through an MCP server and is used from a Slack bot. It is an internal tracking tool, not something employees use.

Tests: run `pytest inventory/ ops_agent/tests/ -q` for the current count.

## Contents

- [Prerequisites](#prerequisites)
- [Setup](#setup)
- [API reference](#api-reference)
- [Background task](#background-task)
- [Ops Agent](#ops-agent)
- [Slack bot](#slack-bot)
- [Django admin](#django-admin)
- [Evaluation](#evaluation)
- [Running tests](#running-tests)
- [Design notes](#design-notes)
- [Known gaps](#known-gaps)
- [Project structure](#project-structure)
- [Appendix: running without Docker](#appendix-running-without-docker)

## Prerequisites

- Docker and Docker Compose
- Git

Nothing else is needed locally for the API. The agent and Slack bot run from a Python virtual environment, see the appendix.

## Setup

### 1. Clone and configure environment

```bash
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

The agent and Slack bot need further variables. Names are listed in `.env.example`; never commit real values.

| Variable | Purpose |
|---|---|
| `ASSETFLOW_BASE_URL` | API base URL the agent calls |
| `ASSETFLOW_USERNAME` / `ASSETFLOW_PASSWORD` | Staff account the agent uses to read and to propose and execute plans |
| `ASSETFLOW_APPROVER_USERNAME` / `ASSETFLOW_APPROVER_PASSWORD` | A second staff account that records approvals. It must differ from the agent account, because the server refuses approval by the plan creator |
| `GROQ_API_KEY` | Hosted model |
| `SLACK_BOT_TOKEN` / `SLACK_APP_TOKEN` | Slack app tokens (socket mode) |

A scan of the full git history found no Slack or Groq token strings, and only `.env.example` is tracked.

### 2. Start the stack

```bash
docker compose up --build
```

| Service | Role |
|---|---|
| `opsagent-web` | Django app via Gunicorn, port 8000 |
| `opsagent-db` | PostgreSQL 16, host port 5433 (container 5432) |
| `opsagent-redis` | Redis 7, host port 6380 (container 6379) |
| `opsagent-worker` | Celery worker |
| `opsagent-beat` | Celery Beat, runs `flag_overdue_checkouts` hourly |

Troubleshooting: `password authentication failed`. Postgres only applies `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` the first time it starts on an empty data volume. If you change them in `.env` later, wipe the volume (this deletes all data):

```bash
docker compose down -v
docker compose up --build
```

Then re-run migrate and a seed command.

### 3. Run migrations

```bash
docker compose exec opsagent-web python manage.py migrate
```

### 4. Seed data

Demo data (idempotent, safe to re-run):

```bash
docker compose exec opsagent-web python manage.py seed_demo_data
```

Creates 8 assets, 4 employees (EMP004 inactive), 5 checkouts (2 overdue, 2 returned on time, 1 returned late), and an API user: username `dhruv`, password `demo12345` (superuser, local use only).

Evaluation data (deterministic, destructive):

```bash
docker compose exec opsagent-web python manage.py seed_eval_data --reset
```

Deletes all assets, employees, checkouts and overdue notices, then creates 8 employees, 12 assets and 7 checkouts covering: duplicate first names (two Amits, two Riyas), an inactive employee, an employee at the 3-checkout limit (EMP004), overdue checkouts, a returned checkout, and an asset in maintenance. Auth users are kept. Without `--reset` it refuses to run on a non-empty database.

`seed_demo_checkouts` adds held, overdue, returned and maintenance checkouts on top of existing assets and employees. It does not check for earlier rows, so running it twice stacks more.

### 5. Authenticate

```bash
curl -X POST http://localhost:8000/api/v1/auth/login/ \
  -H "Content-Type: application/json" \
  -d '{"username": "dhruv", "password": "demo12345"}'
```

Returns `{"refresh": "...", "access": "..."}`. Send the access token on every request:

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

Only `GET /api/v1/health/` is unauthenticated. Everything else returns 401 without a valid token. Authentication uses Django's `User` model with JWT (djangorestframework-simplejwt). The API is staff-only by default.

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
| `POST /plans/` | Yes | Body: `{operations: [...]}`, 1 to 6 checkout or return operations. Dry-runs them and writes nothing. Returns 201 with `plan_id`, `status` (PROPOSED or REJECTED), `expires_at` and one result per operation, even when the plan is rejected |
| `POST /plans/{plan_id}/approve/` | Staff | Body: `{approval_ref}`. Approval by a user other than the plan creator. Safe to call twice |
| `POST /plans/{plan_id}/execute/` | Yes | Only the plan creator. 200 if every operation applied, 409 if any failed (then nothing applied) |

### Business rules and status codes

| Rule | Status |
|---|---|
| Asset not AVAILABLE | 409 |
| Employee `is_active=False` | 400 |
| Employee already has 3 open checkouts | 409 |
| `due_at` not in the future, or more than 30 days out | 400 |
| Unknown `asset_tag` or `employee_code` | 404 |
| Returning an already-returned checkout | 409 |
| Executing a plan that is not approved | 409 |
| Executing a plan that expired (10 minutes) | 409 |
| Approving a plan you created | 403 |

A checkout creates the `CheckOut` row and flips the asset to `CHECKED_OUT` inside one `transaction.atomic()` block, so a failure never leaves the asset half-updated. A return flips the asset to `MAINTENANCE` when `needs_maintenance` is true, else to `AVAILABLE`. Nothing in the API moves an asset from `MAINTENANCE` back to `AVAILABLE`.

Concurrency: `select_for_update()` locks the asset row, then the employee row, before any check. Two simultaneous checkouts of the same asset yield exactly one success and one 409. Two simultaneous checkouts for the same employee cannot exceed the 3-checkout limit. Covered by a real multi-threaded test (`test_concurrent_checkout_only_allows_one`).

## Background task

`flag_overdue_checkouts` finds every open, overdue checkout and creates an `OverdueNotice` dated today. It is idempotent: `get_or_create` on `(checkout, notice_date)` plus a unique constraint means at most one notice per checkout per day. Celery Beat runs it hourly in the Docker stack. It only writes rows and tells nobody. The Render deployment has no worker or broker, so it does not run there.

Run it manually:

```bash
docker compose exec opsagent-web python manage.py shell -c "from inventory.tasks import flag_overdue_checkouts; flag_overdue_checkouts.delay()"
docker compose logs -f opsagent-worker
```

## Ops Agent

### How a change happens

1. A user asks in Slack in plain language, for example "check out the Dell laptop to Amit from engineering for a week".
2. The model reads data through tools and can only propose a change by calling `propose_plan`. It resolves names to codes first and may not use a code it never saw.
3. The server dry-runs the plan and returns what would happen. Nothing changes yet.
4. A human sees the dry-run with names (not only codes) and approves, rejects, or types feedback. Feedback sends the model back to revise.
5. After approval, the graph calls `execute_plan`. The server runs all operations in one transaction or none.

The model has no approve tool, and `execute_plan` is hidden from it. Only the graph can call it, and only after approval.

### Tools

Tools of the admin MCP server (`ops_agent/mcp_server/admin.py`):

| Tool | Use |
|---|---|
| `resolve` | Turn names or partial text into asset tags and employee codes. More than one match means the agent asks which |
| `search_assets` | List assets by text, `status` or `category` |
| `get_asset` | One asset by exact tag, with its holder |
| `employee_summary` | Counts for one employee: lifetime, currently held, overdue, mean hold time |
| `employee_checkouts` | One employee's checkouts, current ones first, up to 20 |
| `list_employees` | Active employees (inactive too if asked), up to 20 |
| `overdue_report` | Checkouts past their due date, up to 20 |
| `propose_plan` | Dry-run 1 to 6 checkout or return operations. Changes nothing |
| `execute_plan` | Hidden from the model. The graph calls it after approval |

An employee-scoped MCP server also exists (`ops_agent/mcp_server/employee.py`, with `my_checkouts` and `my_summary` bound to one employee code). The Slack bot does not use it. It is covered by tests.

### Recovery from a failed dry-run

If a checkout is rejected because the asset is not available, the agent searches once for free assets in the same category, lists up to three, and asks which one you want. It does not choose for you. Your pick becomes a normal plan with the usual approval card. Other rejections (employee at the checkout limit, bad date) are explained and not retried.

Demonstrated, not measured: the frozen eval predates this behaviour and does not cover it. The hosted model was used. The tuned local model is not expected to do this reliably. A recovery attempt costs extra model calls. The loop is bounded by the step limit (8 model calls per user turn); at the limit the bot sends a generic "could not finish" reply. The model's explanation of a rejection can be wrong, so the approval card and the server result are the source of truth.

### What is and is not guaranteed

| Guarantee | Enforced by | Holds for any client |
|---|---|---|
| Only a proposed, unchanged, unexpired plan runs | AssetFlow | Yes |
| All operations apply or none | Database transaction | Yes |
| A plan runs at most once | Row lock | Yes |
| A plan runs only after approval by a different authenticated account than its creator | AssetFlow | Yes |
| The model cannot approve | No approve tool, `execute_plan` hidden from the model | Yes, for this agent |
| Only allowlisted Slack users can request or approve | Slack bot | No, bot only |
| A manager has fewer tools than an administrator | Slack bot, one graph per role | No, bot only |
| A requester cannot approve their own request | Not enforced | No |
| A manager cannot read other employees' data | Not enforced | No |
| The approver is a specific named human | The bot vouches and stores it as `approval_ref` | No, trust in the bot |

### Limits

- **Self-approval is possible in Slack.** A user with `can_approve` can approve a plan they requested. The server sees the plan creator as the agent service account and does not know which human asked. A version that blocks this exists on the branch `employee-admin-system`. It was shelved, not merged.
- **Identity is a claim.** The bot reports who approved. The server stores it but cannot verify it. Real enforcement needs per-user credentials.
- **Roles are bot-side.** The bot uses one set of credentials, so the server cannot tell an administrator from a manager. A manager still sees other people's data through `resolve` and `employee_checkouts`.
- The bot and the MCP server read the same `.env`. Credential separation is by code, not by process.
- Threads and pending plans live in memory. A restart drops them.
- Reads are not scoped per user. Only writes are gated.
- A failure at execute time ends the turn with "Nothing was changed". There is no automatic retry or replanning after it.
- The agent stops after a fixed number of steps and tells the user to rephrase.
- Repairs (asset from `MAINTENANCE` back to `AVAILABLE`) and employee activation are not available through the agent.
- The local fine-tuned model is not safe to run unattended. See the evaluation.
- The Qwen base model is under the Qwen Research License (non-commercial).

### Running the agent

The Slack bot is the supported interface. A development CLI (`ops_agent/agent/cli.py`) also exists and is not documented here.

The model comes from `backend` in `config/agent.yaml`:

| Key | Meaning |
|---|---|
| `backend` | `hosted` (Groq), `ollama_base` or `ollama_tuned` (local Ollama). Use `hosted` for the Slack bot |
| `models` | Model name per backend |
| `temperature`, `reasoning_effort` | Model settings (`reasoning_effort` is hosted only) |
| `max_steps` | Model calls allowed per user turn |
| `report_channel` | Slack channel or DM id that receives the overdue report. Empty turns the report off |
| `report_hour` | Hour of day on the IST clock for the report (21 = 9 PM) |

## Slack bot

The bot is a Slack app in socket mode. Users post requests in a channel and the bot answers in a thread. The approval card with Approve and Reject buttons appears in the same thread so other people can see and click it.

```bash
python -m ops_agent.slack_bot.app
```

Allowed users and roles come from `config/slack_users.yaml`. Each entry has `can_request`, `can_approve` and `role`.

| Role | Tools |
|---|---|
| administrator | All admin tools above |
| manager | `resolve`, `search_assets`, `get_asset`, `employee_checkouts`, `propose_plan`, and `execute_plan` hidden from the model |

A missing `role` means manager. A user who is not listed, or lacks `can_request`, gets "Not authorized" and nothing runs. A thread is bound to the role of the user who started it, and the other role is refused in it. Both roles keep `can_approve`, so a requester can approve their own plan.

- A stale card (plan already approved, rejected or expired) is refused.
- Typing "yes" in the thread does not approve. Only the button does.
- One lock per thread, so a double click runs the plan once.
- Follow-ups inside a bot thread need no tag.

Setup:

1. Create the Slack app, enable socket mode, and add the bot and app tokens to `.env`.
2. Add your Slack member ids to `config/slack_users.yaml`. Copy a member id from the profile menu in Slack.
3. For a demo with approval, use two accounts so the requester and the clicker differ, even though the bot does not stop one person doing both.
4. Set `backend: hosted` in `config/agent.yaml`, then run the command above.

Hosting: the Django app and the bot run as a single free service on Render (`scripts/start.sh` runs migrations, Gunicorn and the bot). A free service sleeps when idle, and the bot sleeps with it.

### Daily overdue report

Every day at `report_hour` (IST) the bot reads the overdue report and sends it to `report_channel`, normally the administrator's DM with the bot. Each line names the asset, its tag, the holder, the holder's code and the days overdue. Nothing is sent when nothing is overdue.

No model is involved and nobody else is contacted. Limits: a run is missed if the bot is down or the host is asleep at that hour, and there is no catch-up. The report shows at most 20 rows and says how many were left out. Holders are not messaged, because Slack users are not mapped to employees. Email is a later step.

## Django admin

Employees are activated and deactivated in the Django admin at `/admin/` (Employees, with an active filter and tick boxes). The agent cannot do this.

- Log in with a separate human superuser (`python manage.py createsuperuser`). The agent and approver accounts are for the API only.
- Deactivating an employee does not remove their open checkouts. They stay in the overdue report until the items come back, and returns still work.
- Assets are not registered in the admin on purpose. Editing status there can create impossible states.
- On Render the page loads unstyled, because no static files are served. It still works. `CSRF_TRUSTED_ORIGINS` is set from `RENDER_EXTERNAL_HOSTNAME` so login works.
- The page is reachable from the internet on a public deployment. Use a strong password.

## Evaluation

The local model (Qwen 2.5 3B, QLoRA fine-tuned) was compared with a hosted model on 78 execution-based cases from 13 held-out templates. Result: hosted 70/78 (90%), fine-tuned 48/78 (62%). The 78 rows are about 6 near-duplicates per template, so the effective sample is about 13. No significance is claimed.

- Full results, limits and per-category table: [data/summary_v2.md](data/summary_v2.md)
- The eval is frozen at git tag `eval-v2-freeze`. It ran on the pre-approval contract, and the model never sees the approve endpoint.
- Run files are in `data/eval_v2/runs/`.
- After the freeze, the agent prompt changed and the admin MCP server gained `list_employees`. A rerun on main would measure a different agent than the frozen results.
- Recovery, roles and the daily report are not part of this eval.
- Reproduction: check out the tag in a separate worktree and run the metrics module. [TODO: add the exact commands.]

## Running tests

Django tests inside Docker:

```bash
docker compose exec opsagent-web pytest -v
```

Full suite from the project virtual environment (Django plus agent and Slack tests):

```bash
pytest inventory/ ops_agent/tests/ -q
```

Coverage: checkout rules and status codes, real-thread concurrency, the return flow including duplicate-return rejection, employee summary values, the overdue report (including an item due exactly now), task idempotency, employee search, the `asset_tag` filter, seed determinism, server-side plan approval (creator cannot approve, unapproved execute is 409, idempotent approve), the agent graph including recovery after a rejection and a reduced tool list, the MCP tools including `list_employees`, the Slack session, and the overdue report formatting and schedule.

## Design notes

- Auth is Django `User` + JWT, separate from `Employee`. `Employee` is a business record (who physically holds an asset) with no login. The API itself is staff-only.
- `select_for_update()` is the only concurrency mechanism for checkout. No application-level locks or sleeps.
- Pagination is DRF `PageNumberPagination`, 20 per page.
- The demo user `dhruv` / `demo12345` is a superuser created by `seed_demo_data` for local convenience. Not a production credential.
- `GET /employees/` omits email so name lookups do not expose contact data.
- The agent writes only through plans. A plan is proposed, dry-run, approved, then executed. The model cannot skip a step.
- The system prompt states rules in general terms. It does not list example words or quote error strings.

## Known gaps

- `SECRET_KEY` in `.env.example` is a short placeholder, so simplejwt warns about key length in tests. Use a random 32+ byte secret outside local use.
- No rate limiting on login or elsewhere.
- No JWT refresh-token rotation or blacklist.
- Direct endpoints (`POST /checkouts/`, return) can be called by any authenticated staff user. Plan execution needs approval by a different staff account.
- No repair operation, so an asset in maintenance stays there until the database is edited.
- Everything under [Limits](#limits) above.

## Project structure

```
.
├── config/                  # settings, urls, celery app, agent.yaml, slack_users.yaml
├── inventory/
│   ├── models.py            # Asset, Employee, CheckOut, OverdueNotice, OperationPlan
│   ├── admin.py             # Employee admin (active/inactive)
│   ├── serializers/
│   ├── views/
│   ├── services/            # checkout, return, plan and reporting logic
│   ├── tasks.py             # flag_overdue_checkouts
│   ├── management/commands/ # seed_demo_*, seed_eval_data
│   ├── migrations/
│   └── tests/
├── ops_agent/
│   ├── agent/               # graph, state, prompts, llm, cli
│   ├── mcp_server/          # admin and employee MCP servers, schemas, read and plan tools
│   ├── slack_bot/           # app.py, session.py, nudge.py (daily report text and schedule)
│   ├── data/                # training-data generation
│   ├── eval/                # eval runner and metrics
│   ├── api_client.py        # HTTP client for the AssetFlow API
│   ├── approval.py          # calls the approve endpoint
│   ├── dates.py, settings.py
│   └── tests/
├── data/
│   ├── summary_v2.md        # eval results
│   └── eval_v2/runs/        # recorded run files
├── notebook/                # training and export notebooks
├── scripts/                 # case builders, smoke test, start.sh
├── Dockerfile
├── docker-compose.yml
├── render.yaml
├── requirements.txt
├── requirements-dev.txt
├── requirements-agent.txt
├── pytest.ini
└── manage.py
```

## Appendix: running without Docker

Requires Python 3.11+, PostgreSQL 16 and Redis (Redis only for Celery).

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pip install -r requirements-agent.txt
cp .env.example .env             # set POSTGRES_HOST=localhost, POSTGRES_PORT to your local Postgres
python manage.py migrate
pytest inventory/ ops_agent/tests/ -q
```