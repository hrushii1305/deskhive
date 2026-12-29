import json

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer

from tickets.models import Ticket


@database_sync_to_async
def can_view_ticket(user, ticket_id):
    """
    The same rules as the REST API (get_queryset):
    an approved member, a ticket in their own organization,
    and customers only see tickets they raised.
    """
    member = getattr(user, "member", None)
    if member is None or member.status != "approved":
        return False
    tickets = Ticket.objects.filter(organization=member.organization)
    if member.role == "customer":
        tickets = tickets.filter(requester=member)
    return tickets.filter(id=ticket_id).exists()


class TicketConsumer(AsyncWebsocketConsumer):
    """
    Live comments for one ticket. Everyone watching the same ticket joins a
    shared group; a new comment is broadcast to that group.

    Before joining, the connection must pass the same checks as the REST API.
    Without them, anyone could listen to any company's ticket comments.
    """

    async def connect(self):
        self.ticket_id = int(self.scope["url_route"]["kwargs"]["ticket_id"])
        self.group_name = f"ticket_{self.ticket_id}"
        self.joined = False

        user = self.scope.get("user")
        if user is None or not user.is_authenticated:
            await self.close()                      # not logged in
            return
        if not await can_view_ticket(user, self.ticket_id):
            await self.close()                      # other company, or not their ticket
            return

        await self.channel_layer.group_add(self.group_name, self.channel_name)
        self.joined = True
        await self.accept()

    async def disconnect(self, close_code):
        if self.joined:
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    # Runs when the server broadcasts a "comment_message" to the group.
    async def comment_message(self, event):
        await self.send(text_data=json.dumps({
            "author": event["author"],
            "body": event["body"],
        }))
