"""
WebSocket security tests: only logged-in, approved members of the ticket's
organization can listen to its live comments (customers: only their own).
"""
import pytest
from asgiref.sync import async_to_sync
from channels.testing import WebsocketCommunicator
from django.contrib.auth.models import User
from rest_framework_simplejwt.tokens import AccessToken

from accounts.models import Member
from deskhive.asgi import application
from organizations.models import Organization
from tickets.models import Ticket

ORIGIN = [(b"origin", b"http://testserver")]   # browsers always send one


def can_connect(ticket_id, token=None, headers=ORIGIN):
    """Open a WebSocket to the ticket and report whether it was accepted."""
    async def run():
        path = f"/ws/tickets/{ticket_id}/"
        if token:
            path += f"?token={token}"
        communicator = WebsocketCommunicator(application, path, headers=headers)
        connected, _ = await communicator.connect()
        await communicator.disconnect()
        return connected
    return async_to_sync(run)()


def make_member(org, username, role, status="approved"):
    user = User.objects.create_user(username=username, password="pass12345")
    return Member.objects.create(
        user=user, organization=org, name=username,
        email=f"{username}@x.com", role=role, status=status,
    )


def token_for(member):
    return str(AccessToken.for_user(member.user))


@pytest.fixture
def setup(transactional_db):
    org_a = Organization.objects.create(name="WS A", slug="ws-a")
    org_b = Organization.objects.create(name="WS B", slug="ws-b")
    people = {
        "owner_a": make_member(org_a, "ws_owner_a", "owner"),
        "owner_b": make_member(org_b, "ws_owner_b", "owner"),
        "cust_a": make_member(org_a, "ws_cust_a", "customer"),
        "other_cust_a": make_member(org_a, "ws_cust_a2", "customer"),
        "pending_a": make_member(org_a, "ws_pending_a", "agent", status="pending"),
    }
    ticket = Ticket.objects.create(
        organization=org_a, title="Secret", description="x", requester=people["cust_a"],
    )
    return people, ticket


def test_no_token_is_refused(setup):
    _, ticket = setup
    assert can_connect(ticket.id) is False


def test_bad_token_is_refused(setup):
    _, ticket = setup
    assert can_connect(ticket.id, token="not-a-real-token") is False


def test_owner_of_same_org_can_listen(setup):
    people, ticket = setup
    assert can_connect(ticket.id, token_for(people["owner_a"])) is True


def test_other_org_is_refused(setup):
    """The tenant leak this fix closes."""
    people, ticket = setup
    assert can_connect(ticket.id, token_for(people["owner_b"])) is False


def test_customer_only_own_ticket(setup):
    people, ticket = setup
    assert can_connect(ticket.id, token_for(people["cust_a"])) is True
    assert can_connect(ticket.id, token_for(people["other_cust_a"])) is False


def test_pending_agent_is_refused(setup):
    people, ticket = setup
    assert can_connect(ticket.id, token_for(people["pending_a"])) is False


def test_foreign_website_is_refused(setup):
    """A page on another domain can't open the socket, even with a valid token."""
    people, ticket = setup
    evil = [(b"origin", b"http://evil.example")]
    assert can_connect(ticket.id, token_for(people["owner_a"]), headers=evil) is False
