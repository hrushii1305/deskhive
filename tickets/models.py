from django.db import models
from organizations.models import Organization
from accounts.models import Member


class Ticket(models.Model):
    STATUS_CHOICES = [
        ('open', 'Open'),
        ('in_progress', 'In Progress'),
        ('resolved', 'Resolved'),
        ('closed', 'Closed'),
    ]
    PRIORITY_CHOICES = [
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
    ]
    # NEW: what kind of problem the ticket is about (set by the AI)
    CATEGORY_CHOICES = [
        ('technical', 'Technical'),
        ('billing', 'Billing'),
        ('account', 'Account'),
        ('general', 'General'),
    ]
    # NEW: what happened with the AI step
    AI_STATUS_CHOICES = [
        ('pending', 'Pending'),            # created, AI not finished yet
        ('done', 'Done'),                  # AI succeeded
        ('needs_review', 'Needs review'),  # AI failed, a human must classify
    ]

    title = models.CharField(max_length=255)
    description = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='open')
    priority = models.CharField(max_length=20, choices=PRIORITY_CHOICES, default='medium')

    # NEW
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, blank=True, default='')
    ai_status = models.CharField(max_length=20, choices=AI_STATUS_CHOICES, default='pending')

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='tickets'
    )
    assigned_to = models.ForeignKey(
        Member,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_tickets'
    )

    requester = models.ForeignKey(
        Member,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_tickets'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"[{self.status}] {self.title}"


class Comment(models.Model):
    ticket = models.ForeignKey(
        Ticket,
        on_delete=models.CASCADE,
        related_name='comments'
    )
    author = models.ForeignKey(
        Member,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='comments'
    )
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Comment by {self.author} on ticket {self.ticket_id}"


class TicketAuditLog(models.Model):
    ticket = models.ForeignKey(
        Ticket,
        on_delete=models.CASCADE,
        related_name='audit_logs'
    )
    actor = models.ForeignKey(
        Member,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='audit_actions'
    )
    action = models.CharField(max_length=50)       # e.g. "status_changed", "claimed"
    old_value = models.CharField(max_length=255, blank=True)
    new_value = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']   # newest first

    def __str__(self):
        return f"{self.action} on ticket {self.ticket_id} by {self.actor}"


def log_ticket_action(ticket, actor, action, old_value="", new_value=""):
    """
    Write an immutable audit-log entry for a ticket action.

    Central helper so every view records audit events the same way —
    if the audit format ever changes, it changes in one place, not many.
    Entries are only ever created here, never updated or deleted
    (append-only = immutable).
    """
    TicketAuditLog.objects.create(
        ticket=ticket,
        actor=actor,
        action=action,
        old_value=str(old_value),
        new_value=str(new_value),
    )