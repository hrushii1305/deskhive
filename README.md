# DeskHive — Multi-Tenant Helpdesk SaaS

A production-deployed, multi-tenant B2B helpdesk platform built with Django and Django REST Framework. Multiple independent organizations manage their support operations on a single application instance, with strict data isolation and role-based access control enforced at the API layer.

**Live demo:** https://deskhive-production.up.railway.app
**API docs (Swagger):** https://deskhive-production.up.railway.app/api/docs/

![CI](https://github.com/hrushii1305/deskhive/actions/workflows/ci.yml/badge.svg)

---

## Overview

DeskHive lets multiple companies (tenants) run their customer support on one deployed instance while guaranteeing that no organization can ever see another's data. Each request is scoped to the authenticated user's organization, and within that organization, a user's role (Owner, Agent, or Customer) determines exactly what they can see and do.

The platform supports full multi-role onboarding: organizations self-register (the registrant becomes Owner), customers self-register into an existing organization, and agents request to join and are approved by the org's Owner. It was built in phases — a shippable, deployed core first, with features layered on top of the live application.

---

## Key Features

- **Multi-tenancy with enforced data isolation** — every query is scoped to the requesting user's organization; cross-tenant access is impossible through the API.
- **Role-Based Access Control (RBAC)** — three roles with distinct permissions:
  - *Owner* — full organization control, sees all tickets, approves agent join requests.
  - *Agent* — works the shared ticket queue: views all org tickets, transitions states, comments, claims tickets.
  - *Customer* — restricted to only the tickets they personally raised.
- **Multi-role onboarding with an approval workflow:**
  - Owners self-register and create a new organization.
  - Customers self-register into an existing organization (immediate access).
  - Agents *request* to join an existing organization and are created in a `pending` state; the org Owner approves or rejects, and an access guard blocks pending agents from any app data until approved. Roles are forced server-side to prevent privilege escalation, and approvals are tenant-scoped so an Owner can only approve agents in their own organization.
- **Concurrency-safe ticket claiming** — agents claim unassigned tickets; a database transaction with `select_for_update()` (row-level locking) prevents two agents claiming the same ticket at once. The first request locks the row and assigns it; a competing request waits, sees it's taken, and is refused with HTTP 409.
- **Automatic ticket assignment** — new tickets are auto-assigned to the least-loaded agent, found in a single query via a filtered `annotate(Count(...))` that counts each agent's active tickets (avoiding N+1 queries).
- **AI ticket triage** — every new ticket is classified by an LLM (category + urgency) in a background Celery task, validated against a strict Pydantic schema, and saved with an audit-log entry. Runs on a local model (Ollama) in development and Gemini in production behind one provider switch; failures fall back to human review. See [AI Ticket Triage](#ai-ticket-triage).
- **Immutable audit log** — every ticket state change (claim, auto-assignment, status change) is recorded in an append-only audit log capturing the actor, action, and old→new values. Entries are never modified or deleted.
- **Asynchronous email notifications (Celery)** — ticket creation/assignment and agent join/approval events trigger background Celery tasks that send real emails (SMTP), so requests return immediately instead of blocking on delivery.
- **Scheduled SLA escalation (Celery Beat)** — a scheduled task periodically finds stale (long-unresolved) tickets and escalates them.
- **Real-time comments (WebSockets)** — Django Channels with a Redis channel layer pushes new comments live to everyone viewing a ticket. Connections are authenticated with the same JWT as the API and tenant-checked exactly like the REST endpoints.
- **Full REST API** — complete CRUD for tickets plus a nested, security-hardened comment system.
- **Interactive API docs** — auto-generated OpenAPI / Swagger UI (drf-spectacular).
- **CI pipeline** — GitHub Actions runs the full test suite (58 tests) on every push.
- **Styled web frontend** — a vanilla-JS UI: login, role-scoped ticket list, ticket detail with claim + comment thread, signup (role picker + org dropdown), pending-approval screen, owner approvals page, and role-aware navigation.

---

## Architecture

### Data Model

| Model | Purpose | Key Relationships |
|-------|---------|-------------------|
| **Organization** | The tenant | Has many Members and Tickets |
| **Member** | A person in an org (Owner/Agent/Customer), with a status (pending/approved/rejected) | Linked one-to-one to a Django auth User; belongs to an Organization |
| **Ticket** | A support request, with an AI-set `category` and an `ai_status` (pending / done / needs_review) | Belongs to an Organization; has an assigned Agent and a Customer requester |
| **Comment** | A message on a ticket | Belongs to a Ticket; written by a Member |
| **TicketAuditLog** | An append-only record of a ticket state change | Belongs to a Ticket; references the acting Member |

### Design Decisions

- **`on_delete` per relationship:** Deleting an Organization cascades to its Members and Tickets (the data is meaningless without the tenant). Deleting a Member sets their Tickets' and Comments' references to null (the records outlive the person — history is preserved).
- **Tenant isolation in `get_queryset`:** Views resolve `request.user.member` → filter all data to `member.organization`. Customers are further narrowed to their own tickets. This is defence-in-depth — isolation lives in the query layer, not just the models.
- **Role & status forced server-side:** Registration and join-request endpoints never trust a role or status from the client — they are set on the server. This prevents a user from signing up as an Owner or self-approving as an Agent.
- **Tenant-scoped approvals:** The approval endpoints require the Owner role *and* scope the query to the Owner's own organization, so an Owner cannot see or approve agents belonging to another organization.
- **Access guard:** A permission class blocks members whose status is not `approved` from accessing app data, so a pending agent can authenticate but sees nothing until an Owner approves them.
- **Concurrency control:** Claiming a ticket is a read-then-write that would race under load. It runs inside `transaction.atomic()` with `select_for_update()`, so the database serialises competing claims instead of letting both succeed.
- **Secure registration:** Public signup creates the User, Organization, and Member together inside a single atomic transaction, so a failure never leaves an orphaned account.
- **Secure nested resources:** Comments live at `/api/tickets/<id>/comments/`. The parent ticket and the comment's author are derived server-side and validated against the org-scoped queryset — never trusted from the request body — preventing broken object-level authorization.
- **Best-effort notifications:** Email tasks are dispatched but never block or fail the core request; a broker/SMTP outage cannot break a ticket creation or an approval.
- **One identity for HTTP and WebSockets:** browsers can't add an `Authorization` header to a WebSocket handshake, so pages send the access token as `?token=`. A Channels middleware validates it with SimpleJWT, the consumer applies the same tenant/role rules as `get_queryset`, and an origin check refuses pages from other domains.
- **Least privilege on tickets:** customers may edit only the title and description of their own tickets (not status or priority, so they can't jump the queue); only the organization owner can delete a ticket, because deletion also removes its audit history. Status, priority, escalation and unassignment changes are all audit-logged.
- **Approved agents only:** auto-assignment considers only approved agents, so pending, rejected or removed agents never receive tickets or ticket emails. Owners remove agents with a soft status change (`removed`), returning their unfinished tickets to the queue; nothing is deleted.
- **Rate limiting:** login (10/min) and the public signup endpoints (20/hour) use DRF's `ScopedRateThrottle` against password guessing and signup spam.
- **XSS-safe frontend:** user-written text is inserted with `textContent`, never `innerHTML`. A shared `authFetch` helper refreshes an expired access token once and retries, so users aren't logged out every few minutes.
- **12-factor config:** all secrets and environment-specific settings (SECRET_KEY, database, email credentials) come from environment variables — never hardcoded.

---

## AI Ticket Triage

**Problem.** Every new ticket has to be read and sorted by a human before the right team picks it up. Urgent tickets (a whole team blocked, money taken wrongly) wait in the same queue as feature requests.

**What it does.** When a ticket is created, a background task asks an LLM for its **category** (technical / billing / account / general) and **urgency** (low / medium / high), then saves the category, sets the priority, and records the change in the audit log. If the AI fails, the ticket is marked `needs_review` for a human.

```
POST /api/tickets/ ──► ticket saved (ai_status=pending) ──► 201 returned instantly
        │ transaction.on_commit
        ▼
Celery worker: classify_ticket(id) ──► LLM ──► Pydantic check ──► category, priority, ai_status=done
                                                     └── any failure ──► ai_status=needs_review
```

### Design decisions

- **Async, after commit.** The task is queued with `transaction.on_commit`, so the request never waits for the model and the worker never looks for an uncommitted row. Tasks receive IDs, not objects.
- **The AI is a helper, not a gatekeeper.** `classify_ticket_text` never raises: timeouts, provider errors and invalid answers all return `None`, which sends the ticket to human review. Ticket creation can't fail because of the AI.
- **Strict output contract.** The model is guided with a JSON schema, and every answer is validated again with a Pydantic model using `Literal` values. An invented category is rejected, not saved.
- **Idempotent.** The task only runs on `ai_status='pending'`, so re-runs and retries never double-charge the AI, overwrite a human's correction, or duplicate audit entries.
- **Server-controlled fields.** `category` and `ai_status` are read-only in the API, so a client can't skip or fake the AI.
- **One interface, swappable providers.** `AI_PROVIDER=ollama` (free local model) or `gemini` (production). Both return the same validated `TicketTriage`; tasks, tests and evals don't change.
- **Retry only what can pass.** Gemini 5xx errors are retried with exponential backoff (2 s, 4 s); 4xx errors (bad key, quota) fail at once.
- **Auditable.** Every AI decision is written to the append-only audit log with `actor=None` (system).

### Measuring accuracy (evals)

Unit tests mock the LLM and check *our* code. A separate eval command runs the **real** model on a labelled set of 20 tickets (5 per category, including ambiguous ones) and reports accuracy:

```bash
python manage.py eval_triage            # all cases
python manage.py eval_triage --limit 5  # quick check
```

Prompt iterations on the dev set (local `qwen3.5:4b`):

| Prompt | Category | Urgency | Both correct |
|--------|----------|---------|--------------|
| v1 — basic definitions | 95% | 80% | 75% |
| v2 — root-cause rule, "slow" = medium, deadlines aren't urgency | 95% | 90% | 90% |
| v3 — a workaround means not high | 100% | 100% | 100% |

Each miss was reviewed (model wrong vs. label wrong) and fixed with a **general** rule, never a ticket-specific one, then all cases were re-run to catch regressions. These scores are on the set used for tuning; a held-out set is the next step for an unbiased number.

### Backfill

Tickets created before the feature existed stay `pending`. A management command triages them, reusing the same idempotent task:

```bash
python manage.py triage_old_tickets --dry-run       # show what would run
python manage.py triage_old_tickets --limit 5       # first 5, in this process
python manage.py triage_old_tickets --queue         # hand them to Celery
python manage.py triage_old_tickets --retry-failed  # also retry needs_review
```

### Configuration

| Variable | Default | Purpose |
|----------|---------|---------|
| `AI_PROVIDER` | `ollama` | `ollama` (local) or `gemini` |
| `AI_MODEL` | `qwen3.5:4b` | Ollama model |
| `GEMINI_API_KEY` | — | Required when `AI_PROVIDER=gemini` |
| `GEMINI_MODEL` | `gemini-3.8-flash` | Gemini model |

---

## Tech Stack

- **Backend:** Python, Django 5.2, Django REST Framework
- **Authentication:** djangorestframework-simplejwt (JWT) for the API; session auth for WebSockets
- **Database:** PostgreSQL (production) / SQLite (local)
- **Async tasks & scheduling:** Celery + Celery Beat (Redis broker)
- **Real-time:** Django Channels + Redis channel layer
- **Email:** SMTP (real delivery) via Celery, console backend in dev
- **AI:** Ollama (local, `qwen3.5:4b`) / Google Gemini via `google-genai` (production), Pydantic structured output
- **Server & static:** Daphne (ASGI) + WhiteNoise
- **API docs:** drf-spectacular (OpenAPI / Swagger)
- **CI:** GitHub Actions
- **Testing:** pytest + pytest-django (58 tests, LLM mocked)
- **Deployment:** Railway

---

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/api/organizations/` | Public list of organizations (for signup) |
| `POST` | `/api/register/` | Public signup — creates a new organization and its Owner |
| `POST` | `/api/register/customer/` | Public — register a Customer into an existing org (role forced) |
| `POST` | `/api/register/agent/` | Public — request to join an existing org as an Agent (pending) |
| `GET` | `/api/pending-agents/` | Owner-only — list pending agent requests in the Owner's org |
| `POST` | `/api/pending-agents/<id>/approve/` | Owner-only — approve a pending agent (org-scoped) |
| `POST` | `/api/pending-agents/<id>/reject/` | Owner-only — reject a pending agent (org-scoped) |
| `GET` | `/api/me/` | Current user's member info (role/status) for role-aware UI |
| `POST` | `/api/members/<id>/remove/` | Owner-only — remove an agent from the org (soft, org-scoped); their open tickets return to the queue |
| `POST` | `/api/token/` | Obtain JWT access + refresh tokens (login) |
| `POST` | `/api/token/refresh/` | Refresh an expired access token |
| `GET` `POST` | `/api/tickets/` | List org tickets (optional `?limit=&offset=` pagination, max 100) / create a ticket |
| `GET` `PUT` `PATCH` `DELETE` | `/api/tickets/<id>/` | Retrieve / update (customers: title & description only) / delete (owner only) |
| `POST` | `/api/tickets/<id>/claim/` | Claim an unassigned ticket (row-level locked) |
| `GET` `POST` | `/api/tickets/<id>/comments/` | List / add comments on a ticket |
| `GET` | `/api/docs/` | Interactive Swagger UI |

Registration and the org list are public; all other endpoints require a valid JWT (`Authorization: Bearer <token>`) and return only data within the authenticated user's organization.

---

## Local Setup

```bash
# Clone and enter the project
git clone https://github.com/hrushii1305/deskhive.git
cd deskhive

# Create and activate a virtual environment
python -m venv venv
venv\Scripts\activate        # Windows
# source venv/bin/activate   # macOS/Linux

# Install dependencies
pip install -r requirements.txt

# Create a .env file with (example):
#   SECRET_KEY=your-secret-key
#   DEBUG=True
#   # Optional — real email; omit to use the console backend:
#   EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
#   EMAIL_HOST_USER=your@gmail.com
#   EMAIL_HOST_PASSWORD=your-app-password
#   DEFAULT_FROM_EMAIL=DeskHive <your@gmail.com>
#   # AI triage (defaults to a local Ollama model):
#   AI_PROVIDER=ollama          # or gemini
#   GEMINI_API_KEY=your-key     # only for gemini

# Redis (for Celery + Channels), e.g. via Docker:
docker run -d -p 6380:6379 --name deskhive-redis redis:7

# Run migrations and create an admin user
python manage.py migrate
python manage.py createsuperuser

# Start the development server
python manage.py runserver

# For async features, in separate terminals:
celery -A deskhive worker --loglevel=info --pool=solo
celery -A deskhive beat --loglevel=info

# AI triage locally: install Ollama, then
ollama pull qwen3.5:4b
```

The app runs at `http://127.0.0.1:8000/` using SQLite locally. Production settings (Postgres, DEBUG off, allowed hosts, email) activate automatically via environment variables.

## Testing

```bash
pytest
```

Tests cover authentication, tenant isolation, RBAC, ticket claiming (200/409), the audit log, and the onboarding/approval workflow — including security cases (privilege-escalation guard, cross-org approval block, and the pending-agent access guard).

AI triage tests replace the LLM with a mock (`unittest.mock.patch`), so they are instant, free and deterministic: success, failure → `needs_review`, idempotent re-runs, invalid model output, provider down, Gemini retry on 5xx, the backfill command, and the read-only API fields. A `conftest.py` fixture forces the local provider with no API key, so no test can call a real model.

Security tests cover the WebSocket (no token, bad token, other organization, other customer, pending agent and foreign-origin connections are refused), customers' edit limits, owner-only deletes, approved-only auto-assignment, agent removal, login rate limiting, opt-in pagination, and audit entries for priority changes and escalations.

---

## Deployment

Railway runs two app services from this repo plus managed Postgres and Redis:

| Service | Command |
|---------|---------|
| `web` | `python manage.py migrate && python manage.py collectstatic --noinput && daphne -b 0.0.0.0 -p $PORT deskhive.asgi:application` |
| `worker` | `celery -A deskhive worker -B --loglevel=info --concurrency=2` (single replica; also runs Beat) |

Pushing to `main` redeploys both; only `web` runs migrations.

---

## Roadmap

The core (above) is built, tested, and deployed. Planned next:

- **Held-out eval set** for an unbiased AI accuracy score, and agent feedback on AI decisions
- **File attachments** via S3 pre-signed URLs
- **WebSocket real-time in production** (Redis + ASGI server on the host)

---

Author [Hrushikesh Saini](https://github.com/hrushii1305).
