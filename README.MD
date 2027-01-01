











# AssetFlow + Ops Agent

Plain-language equipment checkouts from Slack, with a dry-run and a human approval step before any data changes.

- **AssetFlow**: a Django REST API that tracks company equipment checked out to and returned by employees.
- **Ops Agent**: an LLM agent that turns a request into a plan, shows what would happen, and applies it only after approval. It reaches the API through an MCP server.

It is an internal tool for the people who manage equipment, not for the employees who borrow it.

**Stack:** Django, Django REST Framework, PostgreSQL, Redis, Celery, LangGraph, MCP, Slack (socket mode), and Groq, Ollama or vLLM.

## Contents

- [How it works](#how-it-works)
- [Architecture](#architecture)
- [What is and is not guaranteed](#what-is-and-is-not-guaranteed)
- [Quick start: API](#quick-start-api)
- [Run the Slack bot](#run-the-slack-bot)
- [Agent behaviour](#agent-behaviour)
- [API reference](#api-reference)
- [Evaluation](#evaluation)
- [Tests](#tests)
- [Operations](#operations)
- [Limitations](#limitations)
- [Project structure](#project-structure)



## Animated walkthrough

A request in Slack, the dry-run card, approval, and the applied result.

[![Watch the AssetFlow + Ops Agent demo](docs/assetflow_preview.png)](https://github.com/user-attachments/assets/eea9fffb-c49e-4439-945f-d75d0c76f28b)


_Click the preview to watch the 22-second demo._


## How it works

Ask in Slack: *"check out the Dell laptop to Amit from engineering for a week"*.

```mermaid
sequenceDiagram
    actor U as Slack user
    participant B as Slack bot and agent
    participant A as AssetFlow API

    U->>B: Request in plain language
    B->>A: Look up asset and employee codes
    B->>A: propose_plan (dry-run, no asset changes)
    A-->>B: plan_id and result per operation
    B-->>U: Approval card with names
    alt Approve
        U->>B: Click Approve
        B->>A: Approve (approver account)
        B->>A: Execute (agent account)
        A-->>B: All operations applied, or none
        B-->>U: Result
    else Reject
        U->>B: Click Reject
    else Feedback
        U->>B: Type a correction
        B->>A: Propose a revised plan
    end
```

- The model resolves names to codes first and may not use a code it never saw.
- If more than one record matches a name, the agent asks which one.
- The model has no approve tool, and `execute_plan` is hidden from it. Only the graph calls it, after approval.
- Typing "yes" does not approve. Only the button does.


## Architecture

```mermaid
flowchart TB
    U["Slack users"]

    subgraph bot["Slack bot process"]
        S["Allowlist, roles, approval cards"]
        G["Agent graph"]
        R["Daily overdue report loop"]
    end

    L["LLM: Groq or local Ollama"]
    M["Admin MCP server"]

    subgraph api["AssetFlow"]
        D["Django REST API"]
        P[("PostgreSQL")]
    end

    subgraph jobs["Background jobs (Docker stack only)"]
        CB["Celery Beat"]
        Q[("Redis")]
        W["Celery worker"]
    end

    U <--> S
    S <--> G
    G <--> L
    G -->|"read, propose, execute"| M
    R -->|"overdue_report"| M
    R -->|"message to report channel"| U
    M -->|"HTTP, agent account"| D
    S -->|"approve, approver account"| D
    D --> P
    CB --> Q --> W --> P
```

Business rules live in AssetFlow (`inventory/services/`). The agent cannot bypass them because it only talks to the API.

The bot process holds the credentials for both the agent account and the approver account. The server check therefore stops the plan creator from approving, but it cannot prove that a human clicked. That part rests on the bot's code.

## What is and is not guaranteed

| Guarantee | Enforced by | Holds for any client |
|---|---|---|
| Only a proposed, unchanged, unexpired plan runs | AssetFlow | Yes |
| All operations in a plan apply, or none do | Database transaction | Yes |
| A plan runs at most once | Row lock | Yes |
| A plan runs only after approval by a different account than its creator | AssetFlow | Yes |
| The model cannot approve | No approve tool, `execute_plan` hidden | Yes, for this agent |
| Only allowlisted Slack users can request or approve | Slack bot | No, bot only |
| A manager has fewer tools than an administrator | Slack bot | No, bot only |
| A requester cannot approve their own request | **Not enforced** | No |
| A manager cannot read other employees' data | **Not enforced** | No |
| The approver is a specific named person | The bot reports it, the server stores it as `approval_ref` | No, trust in the bot |

The guarantees cover **plans**. The direct checkout and return endpoints can be called by any authenticated staff user without approval.

## Quick start: API

You need Git, Docker and Docker Compose. Commands use Bash syntax. On Windows, use Git Bash for the `curl` examples.

### 1. Clone and configure

```bash
git clone https://github.com/Dhruvnet/Assetflow-OpsAGENT
cd Assetflow-OpsAGENT
cp .env.example .env
```

The defaults in `.env.example` work locally. Outside local use, set `SECRET_KEY` to a random value of at least 32 bytes and turn `DEBUG` off.

### 2. Start, migrate, seed

```bash
docker compose up --build -d
docker compose exec opsagent-web python manage.py migrate
docker compose exec opsagent-web python manage.py seed_demo_data
```

The API is on `http://localhost:8000`. The demo data has 8 assets, 4 employees (`EMP004` inactive), 5 checkouts, and a superuser `dhruv` / `demo12345`.

> **Local use only.** This password is public. Never seed this user into a deployment reachable from the internet.

| Service | Role |
|---|---|
| `opsagent-web` | Django app on Gunicorn, port 8000 |
| `opsagent-db` | PostgreSQL 16, host port 5433 |
| `opsagent-redis` | Redis 7, host port 6380 |
| `opsagent-worker` | Celery worker |
| `opsagent-beat` | Celery Beat, hourly overdue flagging |

### 3. Call the API

```bash
curl -X POST http://localhost:8000/api/v1/auth/login/ \
  -H "Content-Type: application/json" \
  -d '{"username": "dhruv", "password": "demo12345"}'
```

Send the returned access token on every request:

```bash
curl http://localhost:8000/api/v1/assets/ \
  -H "Authorization: Bearer <access_token>"
```

Access tokens last 60 minutes and refresh tokens 1 day.

## Run the Slack bot

The bot runs from a Python 3.11+ virtual environment against the API started above.

### 1. Install

```bash
python -m venv .venv
source .venv/bin/activate        # PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
pip install -r requirements-agent.txt
```

### 2. Create the two service accounts

The server refuses approval by the plan creator, so the bot needs two different staff accounts. Pick your own passwords.

```bash
docker compose exec opsagent-web python manage.py shell -c "from django.contrib.auth.models import User; User.objects.create_user('ops-agent', password='CHANGE-ME-1', is_staff=True)"
docker compose exec opsagent-web python manage.py shell -c "from django.contrib.auth.models import User; User.objects.create_user('ops-approver', password='CHANGE-ME-2', is_staff=True)"
```

### 3. Set the variables in `.env`

| Variable | Purpose |
|---|---|
| `ASSETFLOW_BASE_URL` | API base URL the agent calls |
| `ASSETFLOW_USERNAME`, `ASSETFLOW_PASSWORD` | Agent account: reads, proposes, executes |
| `ASSETFLOW_APPROVER_USERNAME`, `ASSETFLOW_APPROVER_PASSWORD` | Approver account: records approvals |
| `GROQ_API_KEY` | Hosted model |
| `VLLM_BASE_URL`, `VLLM_API_KEY` | vLLM server URL (without `/v1`) and its key. Only for the `vllm_*` backends |
| `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN` | Slack app tokens (socket mode) |

Never commit real values.

### 4. Configure Slack

1. Create a Slack app, enable socket mode, and copy the bot and app tokens into `.env`.
2. Add Slack users in Django admin: member ID, role, `can_request`, `can_approve`, `receives_nudges`.
3. In `config/agent.yaml`, set `backend: hosted`, or `vllm_tuned` to use the fine-tuned model (see [Serve the fine-tuned model](#serve-the-fine-tuned-model-with-vllm)). The committed file is set to `vllm_tuned`.

| `agent.yaml` key | Meaning |
|---|---|
| `backend` | `hosted` (Groq), `ollama_base`, `ollama_tuned`, `vllm_base` or `vllm_tuned` |
| `models` | Model name per backend |
| `temperature`, `reasoning_effort` | Model settings (`reasoning_effort` is hosted only) |
| `max_steps` | Model calls allowed per user turn |
| `report_channel` | Slack channel or DM id for the overdue report. Empty turns it off |
| `report_hour` | Hour of the day in IST for the report (21 means 9 PM) |

### 5. Start

```bash
python -m ops_agent.slack_bot.app
```

Mention the bot in a channel. It answers in a thread, and follow-ups in that thread need no mention.

### Serve the fine-tuned model with vLLM

The bot runs locally. The model runs on a Colab GPU and is reached through a Cloudflare quick tunnel.

1. Open [`notebook/AssetFlow_vLLM_Serving.ipynb`](notebook/AssetFlow_vLLM_Serving.ipynb) in Colab with a GPU runtime.
2. Set `ADAPTER` to the folder that holds your LoRA adapter.
3. Run the cells in order. They start vLLM with an API key, test a tool call, open the tunnel and print two values.
4. Copy `VLLM_BASE_URL` and `VLLM_API_KEY` into your local `.env`.
5. Set `backend: vllm_tuned` in `config/agent.yaml` and restart the bot.

The tunnel URL and key change between sessions, so update `.env` each time. This setup is for demos, not deployment. Anyone with the URL can reach the server, so keep the key private and clear notebook outputs before committing.

### Example screenshots

<table>
  <tr>
    <td width="50%" align="center" valign="top">
      <b>Approval card with dry-run plan</b><br><br>
      <img src="docs/plan.png" alt="Approval card with dry-run plan" width="300">
    </td>
    <td width="50%" align="center" valign="top">
      <b>Result after approval</b><br><br>
      <img src="docs/done.png" alt="Result after approval" width="300">
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <b>Asking a question to Bot</b><br><br>
      <img src="docs/question.png" alt="Bot asking a clarifying question" width="300">
    </td>
    <td width="50%" align="center" valign="top">
      <b>Checkout rejected over 3-item limit</b><br><br>
      <img src="docs/reject-more-than-3-checkouts.png" alt="Checkout rejected over 3-item limit" width="300">
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <b>Admin list</b><br><br>
      <img src="docs/admin_list.png" alt="Admin list" width="300">
    </td>
    <td width="50%" align="center" valign="top">
      <b>Staff list</b><br><br>
      <img src="docs/staff_list.png" alt="Staff list" width="300">
    </td>
  </tr>
</table>

## Agent behaviour

### Roles

| Role | Tools |
|---|---|
| `administrator` | All tools below |
| `manager` | `resolve`, `search_assets`, `get_asset`, `employee_checkouts`, `propose_plan` |

A missing role means `manager`. Unlisted users, and users without `can_request`, are refused. A thread is bound to the role of whoever started it.

Roles only change which tools the bot offers. **They are not data isolation.**

### Tools

| Tool | Use |
|---|---|
| `resolve` | Turn names or partial text into asset tags and employee codes |
| `search_assets` | List assets by text, status or category |
| `get_asset` | One asset by exact tag, with its holder |
| `employee_summary` | Lifetime, held and overdue counts, mean hold time |
| `employee_checkouts` | One employee's checkouts, current first, up to 20 |
| `list_employees` | Active employees (inactive on request), up to 20 |
| `overdue_report` | Overdue checkouts, up to 20 |
| `propose_plan` | Dry-run 1 to 6 checkout or return operations |
| `execute_plan` | Hidden from the model. Called by the graph after approval |

A separate employee-scoped MCP server (`ops_agent/mcp_server/employee.py`) is tested but **not used by the Slack bot**.

### Recovery from a failed dry-run

If an asset cannot be checked out because it is unavailable, the agent looks once for free assets in the same category, offers up to three, and waits for your choice. Your pick goes through a normal approval card. Other rejections (checkout limit, bad date) are explained and not retried.

This is **demonstrated, not measured**. The model's explanation of a rejection can be wrong, so trust the approval card and the server result.

### Daily overdue report

At `report_hour` IST the bot sends the overdue list to `report_channel`: asset, tag, holder, employee code and days overdue. No model is involved. Nothing is sent if nothing is overdue.

A run is missed if the bot is down or the host is asleep, with no catch-up. The report shows at most 20 rows. Holders are not contacted.

## API reference

Base path: `/api/v1/`. All endpoints require a JWT except login, refresh and health, and are staff-only by default.

| Method and path | Notes |
|---|---|
| `POST /auth/login/` | Returns access and refresh tokens |
| `POST /auth/refresh/` | New access token. Body: `{refresh}` |
| `GET /health/` | 200 if the database is reachable, else 503 |
| `POST /assets/` | Create an asset |
| `GET /assets/` | 20 per page. Filters: `status`, `category`, `asset_tag`. `search` matches part of a name or tag |
| `GET /assets/{id}/` | Includes `current_holder` |
| `GET /employees/` | `search` by name or code, filter `is_active`. No email returned |
| `POST /checkouts/` | Body: `{asset_tag, employee_code, due_at, condition_note?}` |
| `POST /checkouts/{id}/return/` | Body: `{condition_note, needs_maintenance}` |
| `GET /employees/{employee_code}/summary/` | Counts and mean hold duration |
| `GET /employees/{employee_code}/checkouts/` | Full history, including checkout ids |
| `GET /reports/overdue/` | Open overdue checkouts, most overdue first |
| `POST /plans/` | Body: `{operations: [...]}`, 1 to 6. Returns 201 with `plan_id`, `status`, `expires_at` and per-operation results, even if rejected |
| `POST /plans/{plan_id}/approve/` | Staff, not the creator. Body: `{approval_ref}`. Safe to repeat |
| `POST /plans/{plan_id}/execute/` | Creator only. 200 if all applied, 409 if any failed |

### Business rules

| Rule | Status |
|---|---|
| Asset not `AVAILABLE` | 409 |
| Employee inactive | 400 |
| Employee already has 3 open checkouts | 409 |
| `due_at` not in the future, or over 30 days out | 400 |
| Unknown `asset_tag` or `employee_code` | 404 |
| Checkout already returned | 409 |
| Plan not approved | 409 |
| Plan expired (10 minutes) | 409 |
| Approving your own plan | 403 |

A return moves the asset to `MAINTENANCE` if `needs_maintenance` is true, otherwise to `AVAILABLE`.

### Concurrency

Checkout runs inside one `transaction.atomic()` block. `select_for_update()` locks the asset row, then the employee row, before any check. Two simultaneous checkouts of one asset give one success and one 409, and the 3-checkout limit holds under concurrency. A real multi-threaded test covers the single-asset case (`test_concurrent_checkout_only_allows_one`).

## Evaluation

A QLoRA fine-tuned Qwen 2.5 3B was evaluated against a hosted model and the untuned base model using 160 execution-based test cases across 8 categories.

| Run | Task success | Success rate | 
|---|---:|---:|
| Fine-tuned 3B (vLLM) | **153/160** | **95.6%** |
| Hosted (`qwen/qwen3.8-27b`) | 142/160 | 88.8% | 
| Base 3B (vLLM) | 70/160 | 43.8% |
| Scripted (harness check, not a model) | 160/160 | 100% | 

The fine-tuned model substantially outperforms the untuned base model, improving task success from 43.8% to 95.6% and reducing `wrong_approved` cases from 34 to 3.

It also scores 11 cases higher than the hosted model. However, this does not establish general superiority. A case-level exact McNemar test gives p ≈ 0.043 (18 cases passed only by the tuned model, 7 only by the hosted model), but assumes independent cases. Grouped by template, the tuned model performs better on 7 templates and the hosted model on 3 (exact sign test, p ≈ 0.34).

The tuned model still performs worse than the hosted model on `handover` and `single_read`, and has more `wrong_approved` cases (3 vs. 1). Despite its higher aggregate task success, it should not yet be considered safe for unattended operation.

#### Evaluation History

The Ops Agent has undergone four evaluation iterations (V0–V3), progressing from initial parser validation to a 160-case execution-based evaluation.

See [`Evaluation History`](EVALUATION_HISTORY.md) for the complete experimental history, including why each evaluation was repeated, changes between runs, performance results, and limitations.


Details and limitations: [`data/eval_v3/summary_v3.md`](data/eval_v3/summary_v3.md).

The Qwen base model is under the Qwen Research License (non-commercial).

## Tests

Django tests in Docker:

```bash
docker compose exec opsagent-web pytest -v
```

Full suite (API, agent and Slack), from the virtual environment with PostgreSQL running. To use the Docker database, set `POSTGRES_HOST=localhost` and `POSTGRES_PORT=5433` in `.env`.

```bash
pytest inventory/ ops_agent/tests/ -q
```

Tests cover checkout and return rules, real-thread concurrency, plan approval, the agent graph and recovery, the MCP tools, the Slack session, seeding, and the overdue report.

## Operations

### Deployment

On Render, the API and bot run as one free web service (`scripts/start.sh` runs migrations, Gunicorn and the bot). A free service sleeps when idle, and the bot sleeps with it. There is no Celery worker or broker there.

### Django admin

Activate and deactivate employees at `/admin/`, using a separate human superuser:

```bash
docker compose exec opsagent-web python manage.py createsuperuser
```

- Deactivating an employee does not close their open checkouts. Returns still work.
- Assets are left out of the admin on purpose, because editing status by hand can create impossible states.
- On Render the admin loads unstyled because static files are not served.
- The page is public on a public deployment. Use a strong password.

### Overdue flagging task

`flag_overdue_checkouts` writes at most one `OverdueNotice` per checkout per day. It notifies nobody and is separate from the Slack report.

```bash
docker compose exec opsagent-web python manage.py shell -c "from inventory.tasks import flag_overdue_checkouts; flag_overdue_checkouts.delay()"
```

### Other seed commands

```bash
docker compose exec opsagent-web python manage.py seed_eval_data --reset
```

**Destructive.** Deletes all assets, employees, checkouts and overdue notices, then loads a fixed evaluation dataset. Login users are kept.

`seed_demo_checkouts` adds more checkouts to existing records. Running it twice adds them twice.

### Database password errors

PostgreSQL applies `POSTGRES_USER`, `POSTGRES_PASSWORD` and `POSTGRES_DB` only when the data volume is empty. If you changed them, reset the volume, then migrate and seed again. **This deletes all data.**

```bash
docker compose down -v
docker compose up --build -d
```

## Limitations

**Security**

- A requester with `can_approve` can approve their own plan.
- The server sees one service account for every Slack user, so it cannot verify who asked or clicked, or enforce roles.
- Managers can still look up any employee. Reads are not scoped per user.
- The bot and MCP server read the same `.env`.
- The vLLM setup exposes the model server on a public tunnel URL, protected only by its API key.
- Direct checkout and return endpoints skip approval.
- No rate limiting, and no refresh-token rotation or blacklist.

**Behaviour**

- Threads and pending plans are held in memory and lost on restart.
- If execution fails, nothing changes and there is no automatic retry.
- After `max_steps` model calls the agent gives up and asks you to rephrase.
- The agent cannot move an asset out of `MAINTENANCE` or activate employees. No API endpoint does the former.

## Project structure

```text
.
├── config/          # Django settings, Celery, agent.yaml, slack_users.yaml
├── inventory/       # models, API, business services, tasks, seed commands, tests
├── ops_agent/
│   ├── agent/       # graph, state, prompts, model client
│   ├── mcp_server/  # admin and employee MCP servers
│   ├── slack_bot/   # app, sessions, daily report
│   ├── data/        # training data generation
│   ├── eval/        # eval runner and metrics
│   └── tests/
├── data/            # eval summary and recorded runs
├── notebook/        # training and export notebooks
├── scripts/         # case builders, smoke test, start script
├── docker-compose.yml
└── render.yaml
```