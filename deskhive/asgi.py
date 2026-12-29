"""
ASGI config for deskhive project.
Routes HTTP to Django and WebSocket connections to Channels consumers.
"""

import os
from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'deskhive.settings')

# Initialize Django's ASGI app FIRST, before importing anything that touches models/routing.
django_asgi_app = get_asgi_application()

from channels.routing import ProtocolTypeRouter, URLRouter
from channels.auth import AuthMiddlewareStack
from channels.security.websocket import AllowedHostsOriginValidator
import tickets.routing
from tickets.ws_auth import JWTQueryAuthMiddleware

application = ProtocolTypeRouter({
    # Regular HTTP requests → normal Django (views, DRF, templates)
    "http": django_asgi_app,

    # WebSocket connections → Channels:
    #   1. only pages from our own domain (Origin must match ALLOWED_HOSTS)
    #   2. session login (admin), then JWT from ?token= (our pages)
    #   3. the consumer itself checks the organization
    "websocket": AllowedHostsOriginValidator(
        AuthMiddlewareStack(
            JWTQueryAuthMiddleware(
                URLRouter(tickets.routing.websocket_urlpatterns)
            )
        )
    ),
})