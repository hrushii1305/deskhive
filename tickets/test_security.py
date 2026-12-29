"""
Tests for the permission and audit gaps found in the self-audit:
auto-assignment, who may edit/delete a ticket, and audit coverage.
"""
from datetime import timedelta

import pytest
from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import Member
from organizations.models import Organization
from tickets.models import Ticket, TicketAuditLog
from tickets.services import get_least_loaded_agent
from tickets.tasks import escalate_stale_tickets


def make_member(org, username, role, status="approved"):
    user = User.objects.create_user(username=username, password="pass12345")
    return Member.objects.create(
        user=user, organization=org, name=username,
        email=f"{username}@x.com", role=role, status=status,
    )


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Sec Org", slug="sec-org")


@pytest.fixture
def owner(org):
    return make_member(org, "sec_owner", "owner")


@pytest.fixture
def agent(org):
    return make_member(org, "sec_agent", "agent")


@pytest.fixture
def customer(org):
    return make_member(org, "sec_cust", "customer")


@pytest.fixture
def ticket(org, customer):
    return Ticket.objects.create(
        organization=org, title="Printer", description="Broken", requester=customer,
    )


def api_as(member):
    client = APIClient()
    client.force_authenticate(user=member.user)
    return client


# ---------- #3 auto-assignment ----------

@pytest.mark.django_db
def test_pending_and_rejected_agents_never_auto_assigned(org):
    make_member(org, "sec_pending", "agent", status="pending")
    make_member(org, "sec_rejected", "agent", status="rejected")
    assert get_least_loaded_agent(org) is None        # nobody approved yet

    approved = make_member(org, "sec_ok", "agent")
    assert get_least_loaded_agent(org) == approved


# ---------- #4 customers' edits ----------

@pytest.mark.django_db
def test_customer_cannot_change_priority(customer, ticket):
    response = api_as(customer).patch(f"/api/tickets/{ticket.id}/", {"priority": "high"})
    assert response.status_code == 403
    ticket.refresh_from_db()
    assert ticket.priority == "medium"


@pytest.mark.django_db
def test_customer_cannot_change_status(customer, ticket):
    response = api_as(customer).patch(f"/api/tickets/{ticket.id}/", {"status": "closed"})
    assert response.status_code == 403


@pytest.mark.django_db
def test_customer_can_edit_title_and_description(customer, ticket):
    response = api_as(customer).patch(
        f"/api/tickets/{ticket.id}/", {"title": "Printer jammed", "description": "Paper stuck"},
    )
    assert response.status_code == 200
    ticket.refresh_from_db()
    assert ticket.title == "Printer jammed"


@pytest.mark.django_db
def test_agent_priority_change_is_audited(agent, ticket):
    response = api_as(agent).patch(f"/api/tickets/{ticket.id}/", {"priority": "high"})
    assert response.status_code == 200
    entry = TicketAuditLog.objects.get(ticket=ticket, action="priority_changed")
    assert (entry.old_value, entry.new_value, entry.actor) == ("medium", "high", agent)


# ---------- #4 delete ----------

@pytest.mark.django_db
def test_customer_and_agent_cannot_delete(customer, agent, ticket):
    assert api_as(customer).delete(f"/api/tickets/{ticket.id}/").status_code == 403
    assert api_as(agent).delete(f"/api/tickets/{ticket.id}/").status_code == 403
    assert Ticket.objects.filter(id=ticket.id).exists()


@pytest.mark.django_db
def test_owner_can_delete(owner, ticket):
    assert api_as(owner).delete(f"/api/tickets/{ticket.id}/").status_code == 204
    assert not Ticket.objects.filter(id=ticket.id).exists()


# ---------- #5 escalation is audited ----------

@pytest.mark.django_db
def test_escalation_writes_audit_entry(ticket):
    # auto_now_add can't be changed with .save(), so use .update()
    Ticket.objects.filter(id=ticket.id).update(created_at=timezone.now() - timedelta(hours=25))

    escalate_stale_tickets()

    ticket.refresh_from_db()
    assert ticket.priority == "high"
    entry = TicketAuditLog.objects.get(ticket=ticket, action="escalated")
    assert entry.actor is None                          # done by the system
    assert (entry.old_value, entry.new_value) == ("medium", "high")


# ---------- #6 rate limits ----------

@pytest.mark.django_db
def test_login_is_rate_limited():
    client = APIClient()
    for _ in range(10):
        r = client.post("/api/token/", {"username": "nobody", "password": "wrong"})
        assert r.status_code == 401
    r = client.post("/api/token/", {"username": "nobody", "password": "wrong"})
    assert r.status_code == 429                         # Too Many Requests


# ---------- #7 opt-in pagination ----------

@pytest.mark.django_db
def test_ticket_list_paginates_only_when_asked(org, owner, customer):
    for i in range(3):
        Ticket.objects.create(organization=org, title=f"T{i}", description="x", requester=customer)
    client = api_as(owner)

    plain = client.get("/api/tickets/")
    assert isinstance(plain.data, list) and len(plain.data) == 3

    page = client.get("/api/tickets/?limit=2")
    assert page.data["count"] == 3
    assert len(page.data["results"]) == 2


# ---------- #12 live broadcast never breaks commenting ----------

@pytest.mark.django_db(transaction=True)
def test_comment_saved_even_if_broadcast_fails(org, customer, ticket):
    from unittest.mock import patch
    with patch("channels.layers.get_channel_layer", side_effect=RuntimeError("redis down")):
        r = api_as(customer).post(f"/api/tickets/{ticket.id}/comments/", {"body": "Any update?"})
    assert r.status_code == 201
    assert ticket.comments.count() == 1
