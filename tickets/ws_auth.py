"""
JWT login for WebSockets.

Browsers can't add an "Authorization: Bearer ..." header to a WebSocket
handshake, so the page sends its access token in the URL instead:
    wss://.../ws/tickets/5/?token=<access token>

This middleware reads that token, checks it exactly like the REST API does
(signature + expiry, via SimpleJWT), and puts the real user in scope["user"].
A missing or bad token leaves the user anonymous, and the consumer refuses it.
"""
from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.middleware import BaseMiddleware
from django.contrib.auth.models import AnonymousUser


@database_sync_to_async
def get_user_from_token(raw_token):
    # Imported here: models can't be imported before Django finishes starting.
    from django.contrib.auth.models import User
    from rest_framework_simplejwt.exceptions import TokenError
    from rest_framework_simplejwt.tokens import AccessToken

    try:
        token = AccessToken(raw_token)              # checks signature + expiry
        return User.objects.get(id=token["user_id"])
    except (TokenError, KeyError, User.DoesNotExist):
        return AnonymousUser()


class JWTQueryAuthMiddleware(BaseMiddleware):
    async def __call__(self, scope, receive, send):
        scope = dict(scope)                         # don't change the caller's copy
        query = parse_qs(scope.get("query_string", b"").decode())
        token = query.get("token", [None])[0]
        if token:
            scope["user"] = await get_user_from_token(token)
        return await super().__call__(scope, receive, send)
