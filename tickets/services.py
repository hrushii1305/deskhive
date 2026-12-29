from django.db.models import Count, Q
from accounts.models import Member


def get_least_loaded_agent(organization):
    # Only APPROVED agents: pending or rejected agents must never receive
    # tickets (or the assignment email with the ticket's details).
    agent = Member.objects.filter(
        organization=organization,
        role='agent',
        status='approved',
    ).annotate(
        open_count=Count(
            'assigned_tickets',
            filter=Q(assigned_tickets__status__in=['open', 'in_progress'])
        )
    ).order_by('open_count', 'id').first()

    return agent