"""
Tests for AI ticket triage.
The real LLM (Ollama) is NEVER called here: we swap it for a fake (mock),
so tests are instant, free, and give the same result every time.
"""
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from rest_framework.test import APIClient

from accounts.models import Member
from organizations.models import Organization
from tickets.ai import TicketTriage, classify_ticket_text
from tickets.models import Ticket, TicketAuditLog
from tickets.tasks import classify_ticket
from io import StringIO

from django.core.management import call_command


# ---------- Fixtures (test data) ----------

@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def ai_org(db):
    return Organization.objects.create(name="AI Org", slug="ai-org")


@pytest.fixture
def ai_customer(db, ai_org):
    user = User.objects.create_user(username="ai_cust", password="pass12345")
    return Member.objects.create(
        user=user, organization=ai_org,
        name="AI Customer", email="ai_cust@ai.com", role="customer",
    )


@pytest.fixture
def pending_ticket(db, ai_org, ai_customer):
    """A fresh ticket: ai_status='pending', priority='medium' (the defaults)."""
    return Ticket.objects.create(
        organization=ai_org,
        title="Charged twice this month",
        description="My card was billed two times for the same plan.",
        requester=ai_customer,
    )


# ---------- 1. The Celery task (classify_ticket) ----------

@pytest.mark.django_db
def test_success_updates_ticket(pending_ticket):
    """Fake AI says billing/high -> ticket gets category, priority, status done."""
    with patch("tickets.tasks.classify_ticket_text") as fake_ai:
        fake_ai.return_value = TicketTriage(category="billing", urgency="high")
        result = classify_ticket(pending_ticket.id)

    pending_ticket.refresh_from_db()
    assert pending_ticket.category == "billing"
    assert pending_ticket.priority == "high"
    assert pending_ticket.ai_status == "done"
    assert result == f"Ticket {pending_ticket.id}: billing/high"
    # the task sent the ticket's real title + description to the AI
    fake_ai.assert_called_once_with(pending_ticket.title, pending_ticket.description)


@pytest.mark.django_db
def test_success_writes_audit_log(pending_ticket):
    """A successful triage leaves one 'ai_triaged' entry with no human actor."""
    with patch("tickets.tasks.classify_ticket_text") as fake_ai:
        fake_ai.return_value = TicketTriage(category="billing", urgency="high")
        classify_ticket(pending_ticket.id)

    entries = TicketAuditLog.objects.filter(ticket=pending_ticket, action="ai_triaged")
    assert entries.count() == 1
    entry = entries.first()
    assert entry.actor is None                      # the AI did it, not a person
    assert entry.old_value == "priority=medium"
    assert entry.new_value == "category=billing, priority=high"


@pytest.mark.django_db
def test_failure_marks_needs_review(pending_ticket):
    """Fake AI returns None (timeout / bad JSON) -> needs_review, nothing else changes."""
    with patch("tickets.tasks.classify_ticket_text") as fake_ai:
        fake_ai.return_value = None
        classify_ticket(pending_ticket.id)

    pending_ticket.refresh_from_db()
    assert pending_ticket.ai_status == "needs_review"
    assert pending_ticket.category == ""            # untouched
    assert pending_ticket.priority == "medium"      # untouched
    assert TicketAuditLog.objects.filter(
        ticket=pending_ticket, action="ai_triage_failed"
    ).count() == 1


@pytest.mark.django_db
def test_already_processed_ticket_is_skipped(pending_ticket):
    """Idempotency: running the task twice must not call the AI again."""
    pending_ticket.ai_status = "done"
    pending_ticket.save()

    with patch("tickets.tasks.classify_ticket_text") as fake_ai:
        result = classify_ticket(pending_ticket.id)

    fake_ai.assert_not_called()
    assert "already processed" in result


@pytest.mark.django_db
def test_missing_ticket_does_not_crash():
    """Ticket deleted before the worker ran -> polite message, no AI call."""
    with patch("tickets.tasks.classify_ticket_text") as fake_ai:
        result = classify_ticket(999999)

    fake_ai.assert_not_called()
    assert "not found" in result


# ---------- 2. The AI helper (classify_ticket_text) ----------
# Here we fake the Ollama client itself, one level deeper.

def test_helper_returns_none_when_ollama_is_down():
    with patch("tickets.ai.ollama.Client") as fake_client_class:
        fake_client_class.return_value.chat.side_effect = ConnectionError("Ollama not running")
        assert classify_ticket_text("Login broken", "Cannot sign in") is None


def test_helper_returns_none_for_invalid_answer():
    """LLM invents a category that isn't allowed -> Pydantic rejects -> None."""
    with patch("tickets.ai.ollama.Client") as fake_client_class:
        fake_client_class.return_value.chat.return_value = {
            "message": {"content": '{"category": "Refunds", "urgency": "high"}'},
            "prompt_eval_count": 10,
            "eval_count": 5,
        }
        assert classify_ticket_text("Refund please", "I want money back") is None


def test_helper_returns_triage_for_valid_answer():
    with patch("tickets.ai.ollama.Client") as fake_client_class:
        fake_client_class.return_value.chat.return_value = {
            "message": {"content": '{"category": "billing", "urgency": "high"}'},
            "prompt_eval_count": 10,
            "eval_count": 5,
        }
        result = classify_ticket_text("Charged twice", "Billed two times")

    assert result == TicketTriage(category="billing", urgency="high")


# ---------- 3. The API (serializer read-only protection) ----------

@pytest.mark.django_db
def test_client_cannot_set_ai_fields(api_client, ai_customer):
    """A customer tries to fake the AI result in the POST body -> ignored."""
    api_client.force_authenticate(user=ai_customer.user)
    response = api_client.post("/api/tickets/", {
        "title": "Login broken",
        "description": "Cannot log in",
        "category": "billing",
        "ai_status": "done",
    })
    assert response.status_code == 201

    ticket = Ticket.objects.get(id=response.data["id"])
    assert ticket.ai_status == "pending"
    assert ticket.category == ""
    
@pytest.mark.django_db
def test_backfill_triages_only_pending(pending_ticket, ai_org):
    """Pending tickets get triaged; already-done tickets are left alone."""
    Ticket.objects.create(
        organization=ai_org, title="Old done ticket", description="x",
        ai_status="done", category="general",
    )
    with patch("tickets.tasks.classify_ticket_text") as fake_ai:
        fake_ai.return_value = TicketTriage(category="billing", urgency="high")
        call_command("triage_old_tickets", stdout=StringIO())

    pending_ticket.refresh_from_db()
    assert pending_ticket.ai_status == "done"
    assert fake_ai.call_count == 1          # only the pending one


@pytest.mark.django_db
def test_backfill_dry_run_changes_nothing(pending_ticket):
    out = StringIO()
    with patch("tickets.tasks.classify_ticket_text") as fake_ai:
        call_command("triage_old_tickets", "--dry-run", stdout=out)

    fake_ai.assert_not_called()
    pending_ticket.refresh_from_db()
    assert pending_ticket.ai_status == "pending"
    assert "Found 1 ticket" in out.getvalue()


@pytest.mark.django_db
def test_backfill_retry_failed_only_with_flag(pending_ticket):
    """needs_review tickets are skipped normally, retried with --retry-failed."""
    pending_ticket.ai_status = "needs_review"
    pending_ticket.save()

    with patch("tickets.tasks.classify_ticket_text") as fake_ai:
        fake_ai.return_value = TicketTriage(category="billing", urgency="high")

        call_command("triage_old_tickets", stdout=StringIO())
        fake_ai.assert_not_called()                     # without the flag: skipped

        call_command("triage_old_tickets", "--retry-failed", stdout=StringIO())

    pending_ticket.refresh_from_db()
    assert pending_ticket.ai_status == "done"
    
    
# ---------- 5. Provider switch ----------

def test_gemini_provider_parses_answer(monkeypatch):
    """AI_PROVIDER=gemini -> uses the (fake) Gemini client, same Pydantic check."""
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")

    with patch("tickets.ai.genai.Client") as fake_client_class:
        fake_response = fake_client_class.return_value.models.generate_content.return_value
        fake_response.text = '{"category": "account", "urgency": "low"}'
        fake_response.usage_metadata.prompt_token_count = 10
        fake_response.usage_metadata.candidates_token_count = 5

        result = classify_ticket_text("Change my email", "New address please")

    assert result == TicketTriage(category="account", urgency="low")


def test_unknown_provider_returns_none(monkeypatch):
    """A typo in AI_PROVIDER must not crash: ticket goes to needs_review."""
    monkeypatch.setenv("AI_PROVIDER", "gemnii")
    assert classify_ticket_text("Login broken", "Cannot sign in") is None
    
def test_gemini_retries_on_server_error(monkeypatch):
    """One 503, then success -> we still get an answer (and don't really sleep)."""
    from google.genai import errors

    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")

    fake_response = type("FakeResponse", (), {})()   # a tiny empty object
    fake_response.text = '{"category": "technical", "urgency": "high"}'
    fake_response.usage_metadata = None

    with patch("tickets.ai.genai.Client") as fake_client_class, \
         patch("tickets.ai.time.sleep") as fake_sleep:
        fake_client_class.return_value.models.generate_content.side_effect = [
            errors.ServerError(503, {"error": {"code": 503, "message": "busy", "status": "UNAVAILABLE"}}),
            fake_response,
        ]
        result = classify_ticket_text("Dashboard down", "Nobody can work")

    assert result == TicketTriage(category="technical", urgency="high")
    fake_sleep.assert_called_once_with(2)   # waited once, for 2 seconds