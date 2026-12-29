from rest_framework.pagination import LimitOffsetPagination


class TicketPagination(LimitOffsetPagination):
    """
    Opt-in pagination: GET /api/tickets/?limit=20&offset=40
    returns {"count", "next", "previous", "results"}.
    Without ?limit the response stays a plain list, so existing pages keep working.
    max_limit stops anyone asking for a million rows at once.
    """
    max_limit = 100
