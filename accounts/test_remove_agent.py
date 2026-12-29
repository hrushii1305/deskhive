"""Owners can remove an agent: no data is deleted, work goes back to the queue."""
import pytest
from django.contrib.auth.models import User
from rest_framework.test import APIClient

from accounts.models import Member
from organizations.models import Organization
from tickets.models import Ticket, TicketAuditLog


def make_member(org, username, role, status="approved"):
    user = User.objects.create_user(username=username, password="pass12345")
    return Member.objects.create(
        user=user, organization=org, name=username,
        email=f"{username}@x.com", role=role, status=status,
    )


def api_as(member):
    # Load the user fresh from the database, like a real request does.
    # (member.user may hold a cached, out-of-date copy of member.status.)
    client = APIClient()
    client.force_authenticate(user=User.objects.get(id=member.user_id))
    return client


@pytest.fixture
def team(db):
    org = Organization.objects.create(name="Rm Org", slug="rm-org")
    other = Organization.objects.create(name="Rm Other", slug="rm-other")
    return {
        "org": org,
        "owner": make_member(org, "rm_owner", "owner"),
        "agent": make_member(org, "rm_agent", "agent"),
        "other_owner": make_member(other, "rm_other_owner", "owner"),
    }


@pytest.mark.django_db
def test_owner_removes_agent_and_work_returns_to_queue(team):
    org, owner, agent = team["org"], team["owner"], team["agent"]
    working = Ticket.objects.create(organization=org, title="A", description="x",
                                    assigned_to=agent, status="in_progress")
    finished = Ticket.objects.create(organization=org, title="B", description="x",
                                     assigned_to=agent, status="resolved")

    response = api_as(owner).post(f"/api/members/{agent.id}/remove/")
    assert response.status_code == 200
    assert response.data["tickets_unassigned"] == 1

    agent.refresh_from_db()
    working.refresh_from_db()
    finished.refresh_from_db()
    assert agent.status == "removed"                       # kept, not deleted
    assert (working.assigned_to, working.status) == (None, "open")
    assert finished.assigned_to == agent                   # history untouched
    assert TicketAuditLog.objects.filter(ticket=working, action="unassigned").count() == 1


@pytest.mark.django_db
def test_removed_agent_is_locked_out(team):
    api_as(team["owner"]).post(f"/api/members/{team['agent'].id}/remove/")
    assert api_as(team["agent"]).get("/api/tickets/").status_code == 403


@pytest.mark.django_db
def test_owner_cannot_remove_agent_of_another_org(team):
    response = api_as(team["other_owner"]).post(f"/api/members/{team['agent'].id}/remove/")
    assert response.status_code == 404


@pytest.mark.django_db
def test_agent_cannot_remove_anyone(team):
    response = api_as(team["agent"]).post(f"/api/members/{team['owner'].id}/remove/")
    assert response.status_code == 403
