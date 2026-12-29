# CLAUDE.md — DeskHive

Context for AI assistants (Claude Code and others) working in this repo.
Read this first. Keep it updated at the end of every working session.

_Last updated: 2026-12-29_

---

## What DeskHive is

A **multi-tenant B2B helpdesk SaaS** built with **Django + Django REST Framework**.
Companies (organizations) sign up, their customers raise tickets, and agents work them.
Live on Railway: `deskhive-production.up.railway.app`.

Owner: Hrushikesh Saini (GitHub: `hrushii1305`). Portfolio project, built to be interview-defensible:
every design decision below has a reason, and changes should keep those reasons intact.

## Stack

| Layer | Tech |
| --- | --- |
| Web / API | Django 5.2, DRF, SimpleJWT (stateless JWT auth) |
| Real-time | Django Channels (WebSockets) + Redis pub/sub for live comments |
| Background jobs | Celery worker + Celery Beat, Redis broker |
| Email | Resend HTTP API (not SMTP — Railway blocks SMTP ports) |
| AI triage | `tickets/ai.py` — `AI_PROVIDER` switch: Ollama locally (`qwen3.5:4b`), Gemini in production (`google-genai`); Pydantic-validated output |
| DB | SQLite locally (`db.sqlite3`), Postgres on Railway (`DATABASE_URL`) |
| Static | WhiteNoise |
| Server | daphne (ASGI). Procfile: `web` (migrate + collectstatic + daphne) and `worker` (celery worker with embedded Beat `-B`) |
| Tests | pytest + pytest-django + pytest-cov |

## Apps

- `organizations/` — `Organization` (the tenant)
- `accounts/` — `Member` (links a Django `User` to an `Organization` with a role: owner / agent / customer), registration, permissions (`IsApprovedMember`)
- `tickets/` — `Ticket`, `Comment`, `TicketAuditLog`, views, serializers, Celery tasks, services, AI triage

## Run locally (Windows)

Activate the venv in every new terminal: `venv\Scripts\activate`

| Terminal | Command |
| --- | --- |
| 1. Redis (WSL, port **6380**) | `wsl redis-server --port 6380` |
| 2. Celery worker | `celery -A deskhive worker --loglevel=info --pool=solo` |
| 3. Django | `python manage.py runserver` |
| 4. Shell / curl / tests | `python manage.py shell`, `pytest` |
| + Ollama app | must be running for AI triage (`ollama ps` to check) |

Notes:
- Redis runs in **WSL on port 6380**. The old Windows Redis 3.0 on 6379 doesn't support modern redis-py — don't use it.
- `--pool=solo` is required on Windows; it runs one task at a time.
- **Restart the Celery worker after any code change** — it loads code once at start. Same for an open Django shell.

## Core rules — do not break these

1. **Tenant isolation.** Every queryset is filtered by the requesting member's organization, derived from the JWT user (`request.user.member`), **never** from request data. Customers additionally see only their own tickets (`requester=member`). Use `get_queryset` for this, in every view.
2. **Server-controlled fields are read-only** in serializers: `organization`, `assigned_to`, `requester`, `category`, `ai_status`, `id`, timestamps. The client must never be able to set them.
3. **Nested resources** (e.g. comments) get the parent ID from the URL and validate it against the org-scoped queryset — never trust a client-supplied parent ID.
4. **Celery tasks take IDs, not objects**, and are queued with `transaction.on_commit(lambda: task.delay(obj.id))` so a worker never looks for a row that isn't committed yet.
5. **Tasks are idempotent.** Use existing state as the marker (e.g. `ai_status != 'pending'` → skip; Beat escalation excludes already-`high` tickets).
6. **Audit log is append-only.** Write entries only via `log_ticket_action(ticket, actor, action, old_value, new_value)`. `actor=None` means "done by the system".
7. **Exactly one Celery Beat process.** Two Beats duplicate every scheduled task.
8. **Concurrency:** ticket claiming uses `select_for_update()` inside `transaction.atomic()`; a second claim gets **409**.
9. Secrets (`SECRET_KEY`, `DATABASE_URL`, API keys) come from environment variables / `.env`, never from code. `.env` is git-ignored.
10. **WebSockets get the same checks as the API.** `tickets/ws_auth.py` reads `?token=` (SimpleJWT `AccessToken`); `TicketConsumer.connect` refuses anonymous users and anyone failing `can_view_ticket` (approved, same org, customers only their own). `AllowedHostsOriginValidator` refuses other domains. Never `accept()` without these.
11. **Ticket edits:** customers may change only `title`/`description` (`CUSTOMER_EDITABLE_FIELDS`); only owners may DELETE (deleting cascades the audit log). Status and priority changes, Beat escalations and unassignments are all audit-logged.
12. **Only `status='approved'` agents** can be auto-assigned. Removing an agent is a soft status change (`removed`) via `POST /api/members/<id>/remove/`; never delete members.
13. **Frontend:** put user text in the page with `textContent`, never `innerHTML` (stored XSS → JWT theft from localStorage). Use `authFetch` from `static/js/api.js` for authenticated calls (refreshes an expired access token once).

## Ticket model (key fields)

- `status`: open / in_progress / resolved / closed (default open)
- `priority`: low / medium / high (default medium) — also set by AI triage and by Beat escalation
- `category`: technical / billing / account / general — blank until AI triage runs
- `ai_status`: pending → done | needs_review (default pending)
- FKs: `organization` (CASCADE), `assigned_to` (SET_NULL), `requester` (SET_NULL)

## Background tasks (`tickets/tasks.py`)

| Task | Trigger | What it does |
| --- | --- | --- |
| `send_ticket_created_email` | ticket created (on_commit) | email to requester via Resend |
| `send_ticket_assigned_email` | ticket auto-assigned or claimed | email to agent |
| `escalate_stale_tickets` | Celery Beat, hourly | open > 24h → priority high (idempotent) |
| `classify_ticket` | ticket created (on_commit) | AI triage, see below |

Auto-assignment: `tickets/services.py → get_least_loaded_agent(org)` — one annotated query (`Count` with `filter=Q(...)`), tie-break by id, returns None if no agents.

## AI triage (Project 1 — merged to `main`, deployed 2026-12-26)

Flow: ticket created → `classify_ticket.delay(id)` on commit → `classify_ticket_text(title, description)` → `TicketTriage` (Pydantic, `Literal` values) or `None` → save `category`, `priority`, `ai_status='done'` + audit entry `ai_triaged`; on `None` → `ai_status='needs_review'` + audit entry `ai_triage_failed`.

- `tickets/conftest.py` (autouse) forces `AI_PROVIDER=ollama` and removes `GEMINI_API_KEY` for every test, so tests never depend on the terminal or call a real LLM.
- `tickets/ai.py` **never raises**: catches connection/timeout errors and `ValidationError`, returns `None`. It decides; it never saves.
- `format=TicketTriage.model_json_schema()` guides the model; `model_validate_json` checks the answer (keep both).
- Local settings: `ollama.Client(timeout=120)`, `keep_alive="30m"`, `think=False`, `temperature=0`. A cold start can take ~60 s; a warm call took ~100 s on the dev laptop.
- `AI_MODEL` env var, default `qwen3.5:4b`.
- Prompt rules (v3): pick category by ROOT CAUSE ("which team must act?"); high = can't work at all / security / money taken wrongly; medium = broken, slow or wrong but can still work; low = questions, routine requests, feedback; a workaround means NOT high; a far-off deadline doesn't make it urgent.
- **After any prompt or model change: warm the model, then re-run `eval_triage` on all cases** and check for regressions. Evals are NOT part of `pytest` (real LLM, slow, ~18 s/ticket warm).
- **Provider switch:** `AI_PROVIDER=ollama` (default, local) or `gemini` (Railway). `get_provider()` reads it at call time. `_ask_ollama` / `_ask_gemini` each return `(text, input_tokens, output_tokens)`; `classify_ticket_text` is the only public function. An unknown provider → `None`.
- Gemini: `GEMINI_API_KEY` (required), `GEMINI_MODEL` (default `gemini-3.8-flash`), 30 s timeout, **retries only 5xx** (`errors.ServerError`) up to 3 tries with backoff 2 s / 4 s. 4xx (bad key, quota) fails at once.
- Gemini free tier is small (~20 requests/day per model) and the flash model returns 503 under load; a 503 storm ends in `needs_review`, not a crash.

### Remaining steps
- [x] Tests with a fake LLM: `tickets/test_ai.py` (9 tests, all pass)
- [x] Eval set: `tickets/evals/triage_cases.json` (20 labelled, 5 per category) + `python manage.py eval_triage [--limit N]`. Prompt v3 = 100% on this dev set (v1 was 75% both-correct)
- [ ] Held-out eval set (~10 new tickets never used for prompt tuning) for an honest score
- [x] `python manage.py triage_old_tickets` backfill (`--dry-run`, `--limit N`, `--queue`, `--retry-failed`). Ran locally on 12 old tickets: 12 done.
- [x] `AI_PROVIDER` switch + Railway `worker` service + env vars + deploy (migration 0005 applied in production)
- [x] README section: problem, design, metrics
- [ ] Live test on production: create a ticket, confirm `AI triage via gemini` in the worker logs
- [ ] Run `triage_old_tickets --queue` on production for old pending tickets
- [ ] Held-out eval set (~10 new tickets) for an honest score

## Testing

- `pytest` from the project root; config in `pytest.ini`.
- Tests use a throwaway test DB. Fixtures don't cross files (use `conftest.py` to share).
- Existing coverage: tenant isolation, customer sees only own tickets, owner sees all, auth required (401), registration (creates User + Org + Member as owner, password never returned, duplicate username → 400). ~85% coverage.
- **Never call a real LLM in tests** — mock it with `unittest.mock.patch`.
- AI tests live in `tickets/test_ai.py` (own fixtures: `ai_org`, `ai_customer`, `pending_ticket`). Two mock levels:
  - task tests patch `tickets.tasks.classify_ticket_text` (**patch where it's used**, not where it's defined)
  - helper tests patch `tickets.ai.ollama.Client` (`.chat.return_value` = fake response dict, `.chat.side_effect` = fake crash)
- `transaction.on_commit` callbacks never fire in normal pytest-django tests (each test's transaction is rolled back), so API create tests don't queue real Celery/AI work.
- Full suite: 30 tests passing (2026-12-24). The first ~14 s is test-DB creation, not test time.

## Conventions

- One git branch per feature (`dayN-...`, `ai-triage`); commit every working step; merge to `main` when done.
- Explain the *why* of a design choice in a comment when it isn't obvious.
- Keep business logic out of views (e.g. `services.py`, `ai.py`); views orchestrate.
- `save(update_fields=[...])` when only some columns change (include `updated_at` so `auto_now` still applies).

## Production (Railway project `appealing-analysis`)

| Service | What runs |
| --- | --- |
| `deskhive` | Procfile `web`: migrate → collectstatic → daphne on `$PORT` |
| `worker` | Custom start command: `celery -A deskhive worker -B --loglevel=info --concurrency=2` (keep exactly ONE worker replica: it also runs Beat) |
| Postgres, Redis | Railway plugins |

- Both app services need the same variables (`DATABASE_URL`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`, `SECRET_KEY`, email key, `AI_PROVIDER=gemini`, `GEMINI_API_KEY`). Copy via Variables → Raw Editor.
- Railway deploys `main` on push. Only `web` runs migrations.
- Celery logs go to stderr, so Railway colours them red; read the level inside the line.

## Known gotchas
- In tests, `force_authenticate(user=member.user)` may reuse a cached `user.member` with an old `status`. Load the user fresh (`User.objects.get(id=member.user_id)`) when a test changes the member's status.
- The full suite (58 tests) takes ~2.5 min on Windows; rate-limit counters live in the cache, which the root `conftest.py` clears before every test.
- Rate limits use the client IP; behind Railway's proxy DRF reads `X-Forwarded-For` (spoofable). Setting `NUM_PROXIES` correctly is a possible hardening step.

- `DEBUG=False` hides tracebacks (blank 500s) — check logs / temporarily enable DEBUG locally.
- `ALLOWED_HOSTS` needs `testserver` for DRF's test client.
- Method indentation slips have caused silent bugs (a `def` nested inside another method is never registered). If a DRF hook "doesn't run", check the indentation.
- Railway deploys `main` only.
- Paste multi-line git commands one at a time: a `git merge` that needs a message opens an editor and swallows the rest. Git editor is set to VS Code (`core.editor "code --wait"`).
- Never paste API keys into chat or code; if one leaks, delete it in AI Studio and create a new one.
- `auto_now_add` fields can't be changed with `.save()`; use queryset `.update()` in tests.

## Session log

| Date | What changed |
| --- | --- |
| 2026-12-21 | AI triage: `category` + `ai_status` fields (migration 0005), `tickets/ai.py`, `classify_ticket` task, `on_commit` for all tasks in `perform_create`, fields read-only in serializer. End-to-end tested (failure → needs_review, success → billing/high). Committed on `ai-triage`. |
| 2026-12-24 | Step 6 done: `tickets/test_ai.py` — 9 mocked tests (success, audit log, failure → needs_review, idempotency skip, missing ticket, Ollama down, invalid category rejected, valid answer, API ignores client-sent `ai_status`/`category`). Full suite 30/30 green. Next: Step 7 eval set. |
| 2026-12-24 | Step 7 done: eval command + 20 labelled cases. v1 75% → v2 90% → v3 100% both-correct (dev set). Fixed 2 wrong labels after review. A cold start caused one 120 s timeout → warm the model before evals. |
| 2026-12-24 | Step 8: `triage_old_tickets` backfill + 3 tests; backfilled 12 old local tickets. |
| 2026-12-26 | Step 9: `AI_PROVIDER` switch (Ollama/Gemini), Gemini 5xx retry + test, `tickets/conftest.py` env isolation, Procfile → single worker with `-B`, Railway `worker` service, merged `ai-triage` → `main` (cf88283), deployed; migration 0005 OK in prod. 36 tests. README AI section. |
| 2026-12-29 | Security audit + fixes on branch `security-fixes`: WebSocket JWT auth + tenant check + origin check, stored-XSS fix (`textContent`), approved-only auto-assignment, customer edit limits + owner-only delete, audit for priority/escalation/unassign, login/signup rate limits, opt-in pagination (`?limit=`), prompt-injection rule in the AI prompt, safe on_commit comment broadcast, `authFetch` token refresh, owner removes agent (accounts migration 0005). 58 tests. Still open: Gemini free-tier quota (~20/day), held-out eval set, re-run `eval_triage` after the prompt change. |
