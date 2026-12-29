from celery import shared_task
from django.core.mail import send_mail
from django.conf import settings
from .models import Ticket
from datetime import timedelta
from django.utils import timezone
from tickets.ai import classify_ticket_text
from tickets.models import Ticket, log_ticket_action


@shared_task
def send_ticket_created_email(ticket_id):
    """Confirm to the requester that their ticket was received."""
    try:
        ticket = Ticket.objects.get(id=ticket_id)
    except Ticket.DoesNotExist:
        return

    if not ticket.requester or not ticket.requester.email:
        return

    send_mail(
        subject=f"[DeskHive] Ticket #{ticket.id} received: {ticket.title}",
        message=(
            f"Hi {ticket.requester.name},\n\n"
            f"We've received your ticket:\n\n"
            f"  #{ticket.id} — {ticket.title}\n"
            f"  Status: {ticket.status}\n"
            f"  Priority: {ticket.priority}\n\n"
            f"Our team will get back to you shortly.\n\n"
            f"— {ticket.organization.name} Support"
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[ticket.requester.email],
        fail_silently=False,
    )


@shared_task
def send_ticket_assigned_email(ticket_id):
    """Tell the agent that a ticket has been assigned to them."""
    try:
        ticket = Ticket.objects.get(id=ticket_id)
    except Ticket.DoesNotExist:
        return

    if not ticket.assigned_to or not ticket.assigned_to.email:
        return

    raised_by = ticket.requester.name if ticket.requester else "Unknown"

    send_mail(
        subject=f"[DeskHive] Ticket #{ticket.id} assigned to you: {ticket.title}",
        message=(
            f"Hi {ticket.assigned_to.name},\n\n"
            f"A ticket has been assigned to you:\n\n"
            f"  Ticket ID : #{ticket.id}\n"
            f"  Title     : {ticket.title}\n"
            f"  Priority  : {ticket.priority}\n"
            f"  Raised by : {raised_by}\n\n"
            f"Description:\n{ticket.description}\n\n"
            f"— {ticket.organization.name} Support"
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[ticket.assigned_to.email],
        fail_silently=False,
    )
    

@shared_task
def escalate_stale_tickets():
    """Escalate tickets open >24h to High priority."""
    cutoff = timezone.now() - timedelta(hours=24)

    stale = Ticket.objects.filter(
        status='open',
        created_at__lt=cutoff,
    ).exclude(priority='high')

    count = 0
    for ticket in stale:
        old_priority = ticket.priority
        ticket.priority = 'high'
        ticket.save(update_fields=['priority', 'updated_at'])
        log_ticket_action(ticket, None, 'escalated',
                          old_value=old_priority, new_value='high')
        count += 1

    return f"Escalated {count} ticket(s)"

@shared_task
def classify_ticket(ticket_id):
    """Ask the AI to classify a ticket and save the result."""
    try:
        ticket = Ticket.objects.get(id=ticket_id)
    except Ticket.DoesNotExist:
        return f"Ticket {ticket_id} not found"

    # Idempotency: only process tickets still waiting for the AI
    if ticket.ai_status != 'pending':
        return f"Ticket {ticket_id} already processed ({ticket.ai_status})"

    result = classify_ticket_text(ticket.title, ticket.description)

    # AI failed → a human must review it
    if result is None:
        ticket.ai_status = 'needs_review'
        ticket.save(update_fields=['ai_status', 'updated_at'])
        log_ticket_action(ticket, None, "ai_triage_failed")
        return f"Ticket {ticket_id}: AI failed, marked needs_review"

    # AI succeeded → save category + priority, and record it in the audit log
    old_priority = ticket.priority
    ticket.category = result.category
    ticket.priority = result.urgency
    ticket.ai_status = 'done'
    ticket.save(update_fields=['category', 'priority', 'ai_status', 'updated_at'])
    log_ticket_action(
        ticket, None, "ai_triaged",
        old_value=f"priority={old_priority}",
        new_value=f"category={result.category}, priority={result.urgency}",
    )
    return f"Ticket {ticket_id}: {result.category}/{result.urgency}"