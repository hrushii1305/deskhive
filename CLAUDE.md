# AI Engineering Notes — Hrushi

Two-month AI engineering roadmap. One section per day.
Each day has: key ideas, code patterns, mistakes I hit, and **My recall** (written by me, from memory).

---

## Day 1 — How LLMs work + first API call

### Key ideas
1. **Next-token prediction** — An LLM doesn't look anything up. It predicts the most likely next token, adds it, and repeats in a loop. "Paris" comes out because it followed "capital of France is" thousands of times in training.
2. **Tokens** — The chunks the model reads and writes. Rule of thumb: 100 English words ≈ 130 tokens. Telugu/Hindi use more tokens per word. You pay for **input tokens** (what you send) and **output tokens** (what it writes); output usually costs more per token.
3. **Context window** — The max tokens the model can handle in **one request** (history + documents + reply). The API is **stateless** (like JWT): it remembers nothing, so your code re-sends the whole chat every time. Long chats get more expensive and can hit the limit.
4. **Temperature** — Controls how the next token is picked. `0` = always the most likely token, same answer every time (use for data extraction). Higher (e.g. `0.8`) = varied, creative (use for brainstorming). Temperature 0 means *consistent*, not *correct*.
5. **Hallucination** — Confident but false output, because the model predicts likely-sounding text instead of checking facts. Fixes: give it the real data (RAG), allow "I don't know", validate output with code, use tools for live data.

### Errors and what they mean
| Code | Meaning | What to do |
| --- | --- | --- |
| 4xx (401, 404, 429) | **Your side** is wrong (bad key, wrong model name, too many requests / quota) | Fix your code or wait for quota reset |
| 5xx (500, 503) | **Server side** problem | Wait and retry |

- Read a traceback **from the bottom up** — the last line is the real error.

### Setup rules
- Install once per project, **activate the venv in every new terminal** (`venv\Scripts\activate`, look for `(venv)`).
- "cannot import" / "No module named" for something I installed → check `(venv)` first.
- API key lives only in `.env`; `.env` is in `.gitignore`.

### Code pattern (Gemini)
```python
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()                 # read .env
client = genai.Client()       # finds GEMINI_API_KEY itself; create ONCE, outside loops

response = client.models.generate_content(
    model="gemini-3.8-flash",
    contents="What is the capital of France?",
    config=types.GenerateContentConfig(temperature=0),
)
print(response.text)                                  # reply
print(response.usage_metadata.prompt_token_count)     # input tokens
print(response.usage_metadata.candidates_token_count) # output tokens
```

### Mistakes I hit
- Values not showing → forgot `print()`.
- `cannot import name 'genai'` → venv wasn't active.
- 503 "high demand" → server busy, not my code.

### My recall (write from memory)
- 
- 
- 

---

## Day 2 — Prompting: roles, clear instructions, few-shot

### Key ideas
1. **Roles**
   - **system** = MY instructions (written in my code, sent first). Like a manager briefing a waiter before the shift.
   - **user** = the customer's input (the ticket).
   - **assistant** = the LLM's reply.
   - *I write the instructions, the LLM follows them and writes the reply.*
2. **Clear instructions** — Say who the model is, what to do, the allowed values, **what each value means**, length/format, and what to avoid ("Do not promise a fix time").
3. **Few-shot** — Show 2–5 **diverse** examples of the exact output. Examples fix the **format**; definitions fix the **judgment**. Examples from only one category make the model lean toward it.
4. **Prompt iteration** — Run on test cases → spot the mistake → add a rule → run again.

### What happened with the ticket classifier
| Version | Result |
| --- | --- |
| v1, no system message | Long essays, invented categories ("User Management / Account Administration"), "Medium to High" |
| v2, system message | Short, only allowed categories, but format varied ("Category" vs "category") |
| v3, + few-shot examples | Exact format every time: `category: X, urgency: Y` |
| + category definitions | 500 error on invoice page fixed: billing ❌ → technical ✅ |

### Code pattern (Ollama, local model — free, no quota)
```python
import ollama

MODEL = "qwen3.5:4b"

def ask(prompt, temperature=0, system=None):
    messages = []
    if system:                                            # only if I gave instructions
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})  # always

    response = ollama.chat(
        model=MODEL,                    # left: Ollama's name, right: my variable
        messages=messages,
        options={"temperature": temperature},
        think=False,                    # skip hidden reasoning = faster
    )
    return response["message"]["content"]   # open "message" box, then "content"
```

### Engineering lessons
- Free-tier quotas are **per model per day**; **every retry counts** against the quota.
- Retry only 5xx (`ServerError`); retrying a 4xx is pointless.
- Network calls can also fail without a status code ("Server disconnected") — needs timeouts.
- Local models (Ollama) = unlimited practice; cloud models = stronger for final demos.
- The LLM **decides**, my code **acts** (e.g. DeskHive saves the category, Celery routes it).

### Mistakes I hit
- `ask() got an unexpected keyword argument 'system'` → function definition didn't have the parameter.
- `Extra inputs are not permitted` → wrote `system=` instead of `system_instruction=` (Pydantic config).
- `unexpected keyword argument 'MODEL'` → Python is case-sensitive; it's `model=MODEL`.
- `NameError: genai` → old Gemini line left in the file.
- `'str' object has no attribute 'text'` → Ollama `ask()` returns plain text.

### My recall (write from memory)
- 
- 
- 

---

## Day 3 — Structured output (JSON + Pydantic)

### Key ideas
1. **Text answers break code** — `category: technical, urgency: high` has to be cut apart by hand, and any small format change breaks it. **JSON** is a format every language reads automatically: `{"category": "technical", "urgency": "high"}`.
2. **Treat LLM output like an untrusted client request** — validate it with **Pydantic** before it touches the database, the same as a FastAPI request body.
3. **`Literal[...]` = exact allowed values** — `"High"` ≠ `"high"`, `"Tech Issues"` is rejected. The prompt's rules are now *enforced by code*.
4. **`format=` schema** — Ollama blocks every token that doesn't fit the shape (connects to Day 1: it limits which next tokens are allowed).
5. **Defense in depth** — `format=` *guides* the model, Pydantic *checks* the result. Keep both: replies can be cut off, and other providers may not support `format=`.
6. **AI is a helper, not a gatekeeper** — if validation fails, the ticket is still created, fields stay empty or "needs review", a human handles it, and the bad answer is logged.

### Code pattern
```python
from typing import Literal
from pydantic import BaseModel, ValidationError

class TicketTriage(BaseModel):                       # the contract
    category: Literal["technical", "billing", "account", "general"]
    urgency: Literal["low", "medium", "high"]

response = ollama.chat(
    model=MODEL,
    messages=[{"role": "system", "content": SYSTEM},
              {"role": "user", "content": ticket}],
    format=TicketTriage.model_json_schema(),          # guide the shape
    options={"temperature": 0},
    think=False,
)
text = response["message"]["content"]
try:
    result = TicketTriage.model_validate_json(text)   # check the shape
    # result.category, result.urgency  (dot access, like a Django model)
except ValidationError:
    result = None                                      # → needs human review
```

### Results
- All 4 test tickets returned validated objects with correct category + urgency.
- All 3 bad answers rejected: `"High"` (wrong case), `"Tech Issues"` (not allowed), cut-off JSON.

### How this goes into DeskHive
Ticket created → Celery task → `classify(ticket.description)` → if valid: `ticket.category = result.category`, `ticket.priority = result.urgency` → if `None`: leave empty / "needs review", log it.

### My recall (write from memory)
- 
- 
- 

---

## Day 4 — Streaming + async

### Key ideas
1. **Streaming** — Send each token to the user as soon as it's written. Total time is the same; **time to first token** drops from ~15 s to ~0.5 s, so the app *feels* fast.
   - **Stream for humans reading** (chatbots, long answers). **Don't stream for code** (the ticket classifier needs the full JSON for Pydantic).
2. **Generators (`yield`)** — `return` gives one value and ends; `yield` hands out values one at a time, pausing in between. `stream=True` makes `ollama.chat` return a generator of chunks.
   - Saw real tokens: "rhythmic" arrived as `" rhyth"` + `"mic"`. Tokens are pieces of words.
3. **Async** — `async def` + `await` = "while this waits, serve other requests." 5 users × 10 s: without async the last user waits ~50 s, with async ~10 s. (A single laptop model may still be the bottleneck.)
4. **Timeouts** — Give up after X seconds instead of hanging forever. Pick a value just above the normal slowest response. Too short = normal requests fail; too long = users wait on broken requests.

| Idea | Problem it solves |
| --- | --- |
| Streaming | User staring at a blank screen |
| Async | One slow request freezing the server |
| Timeout | A stuck request hanging forever |
| Retries | Temporary 5xx server errors |

### Code pattern — streaming FastAPI endpoint
```python
import ollama
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

MODEL = "qwen3.5:4b"
app = FastAPI()
client = ollama.AsyncClient(timeout=60)    # async, created once, 60 s limit

class ChatRequest(BaseModel):
    message: str

async def generate(message: str):           # async generator
    stream = await client.chat(
        model=MODEL,
        messages=[{"role": "user", "content": message}],
        stream=True,
        think=False,
    )
    async for chunk in stream:
        yield chunk["message"]["content"]   # each yield = one piece sent to the user

@app.post("/chat")
async def chat(req: ChatRequest):
    return StreamingResponse(generate(req.message), media_type="text/plain")
```
Run: `uvicorn chat_api:app --reload`
Test: `curl.exe -N -X POST http://127.0.0.1:8000/chat -H "Content-Type: application/json" -d "{\"message\": \"Write 3 sentences about rain\"}"`
(`-N` shows data as it arrives; Swagger `/docs` waits for the full response, so it can't show streaming.)

### Mistakes I hit
- `SyntaxError: invalid decimal literal` → model name without quotes; quotes make it text.
- `'uvicorn' is not recognized` → FastAPI not installed in *this* venv (each project's venv is separate).
- Without `end=""`, every chunk printed on its own line.

### My recall (write from memory)
- 
- 
- 

---

## Day 5 — Chat memory + cost

### Key ideas
1. **Memory = history you re-send** — The model is stateless. Every turn: (1) add the user message to the stored history, (2) send the whole history, (3) save the model's reply as `"assistant"`. Roles alternate user → assistant → user… and always end with the new user message.
2. **Conversation ID** — Keeps each user's chat separate (`c1` remembered my name, `c2` didn't).
3. **Where to store history** — In-memory dict is lost on restart and not shared across servers (fine for learning). Real apps use a database (Postgres).
4. **Stream the pieces, save the finished thing** — Collect chunks into `full_reply` and save it once, *after* the loop. Saving inside the loop would store 20 half-sentences.
5. **Mistakes in history carry forward** — The model wrote "Hrush" and said Korutla is in Andhra Pradesh (it's in Jagtial, Telangana: a hallucination), then repeated both later because they were saved in the history.
6. **Trimming** — `history[-10:]` keeps the last 10 messages. Forgets old facts. Summarising old turns keeps key facts but costs an extra call. Always keep the system message. Real apps combine all three.
7. **Cost** — `cost = input/1M × input_price + output/1M × output_price`. In chats, **input (re-sent history) dominates**. Example: 10,000 input + 200 output = $0.00825; trimmed to 2,000 input = $0.00225 (73% cheaper).
8. **Wordy replies are paid twice** — once as output, then as input on every later turn. Keep replies short; trim history.

### Measured on my server (no trimming yet)
| Message | Input tokens | Output tokens |
| --- | --- | --- |
| 1 | 19 | 19 |
| 2 | 53 | 78 |
| 3 | 150 | 64 |
Input nearly tripled each turn; the long 78-token reply came back as input in turn 3.

### Code pattern — memory + trimming + cost log
```python
conversations = {}                      # conversation_id → list of messages
MAX_MESSAGES = 10
INPUT_PRICE = 0.75                      # $ per 1M tokens (cloud price, for estimates)
OUTPUT_PRICE = 3.75

class ChatRequest(BaseModel):
    conversation_id: str
    message: str

async def generate(conversation_id: str, message: str):
    history = conversations.setdefault(conversation_id, [])   # get or create
    history.append({"role": "user", "content": message})
    history_to_send = history[-MAX_MESSAGES:]                  # trim what we send

    stream = await client.chat(model=MODEL, messages=history_to_send,
                               stream=True, think=False)
    full_reply = ""
    async for chunk in stream:
        piece = chunk["message"]["content"]
        full_reply += piece
        yield piece
        if chunk["done"]:                                      # last chunk has the counts
            input_tokens = chunk["prompt_eval_count"]
            output_tokens = chunk["eval_count"]
            cost = input_tokens / 1_000_000 * INPUT_PRICE + output_tokens / 1_000_000 * OUTPUT_PRICE
            print(f"[{conversation_id}] input={input_tokens} output={output_tokens} cost=${cost:.6f}")

    history.append({"role": "assistant", "content": full_reply})   # save once, after the loop

@app.post("/chat")                       # the decorator CREATES the route
async def chat(req: ChatRequest):
    return StreamingResponse(generate(req.conversation_id, req.message),
                             media_type="text/plain")
```

### Mistakes I hit
- `{"detail":"Not Found"}` (404) → the `@app.post("/chat")` block got lost while pasting; `/docs` showed "No operations defined".
- Opening `127.0.0.1:8000` shows 404 normally (no `/` route); use `/docs` to see all routes.
- The cost log prints in the **uvicorn terminal**, not the curl terminal.

### Part 2: chat history in Postgres (done)

**Table design: one row per message** (not one row per exchange)
| Column | Type | Purpose |
| --- | --- | --- |
| `id` | `SERIAL PRIMARY KEY` | Unique ID **and** order (`ORDER BY id`) |
| `conversation_id` | `TEXT`, **indexed** | Which chat; index = fast lookups |
| `role` | `TEXT` | `user` / `assistant` |
| `content` | `TEXT` | The message |
| `input_tokens`, `output_tokens` | `INTEGER`, nullable | Only on assistant rows |
| `cost` | `NUMERIC(12, 8)` | Exact decimals for money |
| `created_at` | `TIMESTAMPTZ DEFAULT NOW()` | When saved |

Why one row per message: matches Ollama's message list directly, handles a failed reply cleanly (no half-empty row), and system/summary messages are just more rows.
- **Index ≠ order.** An index makes lookups fast; `ORDER BY` decides the order.

**Postgres in Docker** (no install needed):
```
docker run --name llm-postgres -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=chats -p 5433:5432 -d postgres:16
docker start llm-postgres      # every time after
pip install "psycopg[binary]"  # psycopg 3 driver
```
`DB_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5433/chats")` — in real projects this lives in `.env`.

**Helpers** (`%s` placeholders = safe from SQL injection; `with psycopg.connect(...)` commits and closes):
```python
def save_message(conversation_id, role, content, input_tokens=None, output_tokens=None, cost=None):
    with psycopg.connect(DB_URL) as conn:
        conn.execute("""INSERT INTO messages
            (conversation_id, role, content, input_tokens, output_tokens, cost)
            VALUES (%s, %s, %s, %s, %s, %s)""",
            (conversation_id, role, content, input_tokens, output_tokens, cost))

def load_history(conversation_id):
    with psycopg.connect(DB_URL) as conn:
        rows = conn.execute(
            "SELECT role, content FROM messages WHERE conversation_id = %s ORDER BY id",
            (conversation_id,)).fetchall()
    return [{"role": role, "content": content} for role, content in rows]
```
`generate` keeps the same 5 steps: load history → add + save user message → trim + send → stream + collect tokens → save assistant reply with tokens and cost.

**Result:** after a full server restart the model still knew my name. Table rows: user (no tokens), assistant 19/19 tokens, user, assistant 52/18 tokens.

**Mistakes I hit**
- `failed to connect to the docker API` → Docker Desktop wasn't running.
- `password authentication failed for user "postgres"` → **two Postgres servers on port 5432** (an older local install + Docker). `netstat -ano | findstr :5432` showed two processes. Fix: run Docker's on **5433** (`-p 5433:5432`) and use port 5433 in the URL.

### My recall (write from memory)
- 
- 
- 

---

## Project 1 — AI ticket triage in DeskHive (in progress)

### What it does
New ticket → saved instantly → Celery task asks the LLM for category + urgency → validated with Pydantic → saved on the ticket + audit log. If the AI fails, the ticket is marked `needs_review` for a human.

### Design decisions
| Decision | Why |
| --- | --- |
| New `category` field (technical/billing/account/general), blank until AI runs | Category only exists after the AI |
| New `ai_status` field: `pending` → `done` / `needs_review` | A blank category can't tell "still running" from "failed"; `priority='medium'` can't tell "AI chose medium" from "default" |
| Reuse `priority` for urgency | Choices already match (low/medium/high) |
| Audit log with `actor=None` | Every AI change is visible; `None` = done by the system |
| Old tickets → `pending` + a later **backfill** command | Makes "pending" true for them |

### Key code
- `tickets/ai.py` → `classify_ticket_text(title, description)` returns a `TicketTriage` or `None`. **Never raises** (catches timeouts/connection errors and `ValidationError`), uses `logging`, decides but never saves. Prompt has category **and urgency** definitions.
- `tickets/tasks.py` → `classify_ticket(ticket_id)`:
  - passes the **ID**, not the object
  - **idempotent**: `if ticket.ai_status != 'pending': return` (stops repeat AI cost, overwriting a human's correction, duplicate audit entries)
  - `None` → `needs_review`; success → category + priority + `done`, `save(update_fields=[...])`, audit entry
- `views.py` → `transaction.on_commit(lambda: classify_ticket.delay(ticket.id))` — queue the task only after the ticket is committed, so a fast worker never looks for a ticket that isn't saved yet (race condition). Email tasks wrapped the same way.
- `serializers.py` → `category`, `ai_status` in `fields` (visible) **and** `read_only_fields` (only the AI task sets them). Otherwise a customer could send `"ai_status": "done"` to skip the AI, PATCH it to `pending` to re-run it, or set their own category to jump the queue.

### Test results
- Security: sent `"ai_status": "done"` on create → response showed `pending` (ignored).
- Failure path: AI timed out at 60 s → task finished, ticket `needs_review`, nothing crashed.
- Success path: `billing/high` for "charged twice", input=179 output=21 tokens, **101 s** on my laptop.
- Idempotency: running the task twice → "already processed (done)".

### Lessons
- **Cold start**: Ollama unloads the model after ~5 min idle; reloading took ~60 s. Fix: `keep_alive="30m"` + `timeout=120` for local dev.
- **Restart the Celery worker (and open a new Django shell) after code changes** — they load code once at start. I found this by reading timestamps: the task failed after 60 s even though I'd set 120.
- `--pool=solo` on Windows runs one task at a time.
- `.delay()` returns an `AsyncResult` receipt immediately; it doesn't wait.
- Thinking models write hundreds of hidden tokens; `think=False` skips that.
- **Changing `AI_MODEL` isn't enough for production**: the `ollama` library always calls the local Ollama app. Railway needs a different provider (`google-genai`) → plan an `AI_PROVIDER` switch.

### Step 6 — Tests with a fake LLM (mocking) — 2026-12-24
**Why mock:** a real LLM in tests is slow (~100 s), can cost money, and gives different answers → flaky tests. A mock returns an instant, fixed answer, so we test **our** code (saving, audit log, failure handling), not the model.

```python
from unittest.mock import patch
with patch("tickets.tasks.classify_ticket_text") as fake_ai:
    fake_ai.return_value = TicketTriage(category="billing", urgency="high")
    classify_ticket(ticket.id)
fake_ai.assert_called_once_with(ticket.title, ticket.description)
```

| Tool | What it does |
| --- | --- |
| `return_value` | what the fake gives back |
| `side_effect = ConnectionError(...)` | the fake **raises** (pretend Ollama is down) |
| `assert_called_once_with(...)` / `assert_not_called()` | check if/how the fake was called |
| `fake_client_class.return_value.chat` | `ollama.Client(...)` → fake client → its `.chat` method |
| `refresh_from_db()` | reload the row the task changed |

- **Patch where it's used, not where it's defined.** `from tickets.ai import classify_ticket_text` copies the name into `tasks.py`, so patch `tickets.tasks.classify_ticket_text` (like your own saved contact vs the company directory).
- Two levels: task tests fake `classify_ticket_text`; `ai.py` tests fake `ollama.Client` (one level deeper, to test the helper itself).
- `on_commit` never fires inside a test (transaction is rolled back) → the API test doesn't trigger real AI.
- pytest-django runs DB tests first, non-DB tests last → a file can appear twice in the output.
- Result: 9/9 new tests, 30/30 total; ~14 s was creating the test DB.

### Step 7 — Eval set (measuring the AI) — 2026-12-24
**Tests vs evals:** tests check **our code** with a fake LLM (pass/fail, every run). Evals check **the AI's answers** with the real LLM (a score, run by hand after a prompt/model change).

- Files: `tickets/evals/triage_cases.json` (20 tickets + correct labels), `tickets/management/commands/eval_triage.py` (custom `manage.py` command: `BaseCommand`, `handle()`, `add_arguments` for `--limit`).
- A failure (`None`) counts as wrong → honest score.
- Reuses the real `classify_ticket_text`, so it measures the real prompt.

| Prompt | Category | Urgency | Both |
| --- | --- | --- | --- |
| v1 | 95% | 80% | 75% |
| v2 + root cause, "slow" = medium, deadline ≠ urgent | 95% | 90% | 90% (but #3 regressed) |
| v3 + workaround ≠ high | 100% | 100% | 100% |

**Lessons**
- Read each miss and ask: **AI wrong or my label wrong?** I fixed 2 of my own labels (#10, #11 → high).
- Single-label system → a rule for ambiguous tickets: pick the **root cause** ("which team must act?").
- The AI follows your words literally: **gaps in the rules become its mistakes**.
- **Regression**: a fix breaks something that used to pass → always re-run ALL cases.
- Write **general** rules, never ticket-specific ones ("GST → low"). Otherwise you get **overfitting**: 100% on the test, bad on real tickets.
- 100% on the tuning (dev) set isn't the real accuracy → need a **held-out** set.
- Warm the model first (`ollama run qwen3.5:4b "hi"`): a cold start caused a 120 s timeout.

### Run locally (4 terminals + Ollama app)
```
wsl redis-server --port 6380
celery -A deskhive worker --loglevel=info --pool=solo
python manage.py runserver
(4th terminal for curl / shell)
```

### Remaining steps
- [x] 6. Tests with a fake LLM (no real model calls) — 9 pass, suite 30/30
- [x] 7. Eval set: 20 labelled tickets, 75% → 100% (dev set)
- [ ] 8. Backfill command for old `pending` tickets
- [ ] 9. `AI_PROVIDER` switch (Ollama local / Gemini on Railway) + deploy
- [ ] README: problem, design, metrics

