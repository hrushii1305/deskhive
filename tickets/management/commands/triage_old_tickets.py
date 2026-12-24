"""
Backfill: run AI triage on old tickets that are still 'pending'
(tickets created before the AI feature existed).

Usage:
    python manage.py triage_old_tickets --dry-run       # only show what would run
    python manage.py triage_old_tickets --limit 2       # first 2 only
    python manage.py triage_old_tickets                 # all pending, one by one (needs Ollama)
    python manage.py triage_old_tickets --queue         # hand them to Celery instead
    python manage.py triage_old_tickets --retry-failed  # also retry 'needs_review' tickets

Safe to stop (Ctrl+C) and run again: finished tickets are 'done',
so classify_ticket skips them (idempotent).
"""
import time

from django.core.management.base import BaseCommand
from django.db.models import Count

from tickets.models import Ticket
from tickets.tasks import classify_ticket


class Command(BaseCommand):
    help = "Run AI triage on old tickets that are still pending."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=None,
                            help="Only process the first N tickets")
        parser.add_argument("--dry-run", action="store_true",
                            help="Show which tickets would run, change nothing")
        parser.add_argument("--queue", action="store_true",
                            help="Send to Celery instead of running here")
        parser.add_argument("--retry-failed", action="store_true",
                            help="Also retry tickets marked needs_review")

    def handle(self, *args, **options):
        statuses = ["pending"]
        if options["retry_failed"]:
            statuses.append("needs_review")

        # Only IDs, oldest first: small in memory, and matches "pass IDs to tasks"
        tickets = Ticket.objects.filter(ai_status__in=statuses).order_by("id")
        if options["limit"]:
            tickets = tickets[: options["limit"]]
        ids = list(tickets.values_list("id", flat=True))

        self.stdout.write(f"Found {len(ids)} ticket(s) to triage: {ids}")

        if not ids or options["dry_run"]:
            if options["dry_run"]:
                self.stdout.write("Dry run: nothing changed.")
            return

        # classify_ticket only works on 'pending', so reset failed ones first
        if options["retry_failed"]:
            reset = Ticket.objects.filter(id__in=ids, ai_status="needs_review").update(
                ai_status="pending"
            )
            self.stdout.write(f"Reset {reset} needs_review ticket(s) to pending")

        # Option A: let Celery do the work in the background
        if options["queue"]:
            for ticket_id in ids:
                classify_ticket.delay(ticket_id)
            self.stdout.write(self.style.SUCCESS(
                f"Queued {len(ids)} ticket(s). Watch the Celery worker log."
            ))
            return

        # Option B: run here, one by one (call the task as a normal function)
        start = time.perf_counter()
        for i, ticket_id in enumerate(ids, start=1):
            t0 = time.perf_counter()
            result = classify_ticket(ticket_id)
            self.stdout.write(f"[{i}/{len(ids)}] {time.perf_counter() - t0:5.1f}s  {result}")

        # Summary straight from the database (the source of truth)
        summary = (
            Ticket.objects.filter(id__in=ids)
            .values("ai_status")
            .annotate(n=Count("id"))
        )
        counts = {row["ai_status"]: row["n"] for row in summary}
        self.stdout.write("\n===== BACKFILL DONE =====")
        self.stdout.write(f"done         : {counts.get('done', 0)}")
        self.stdout.write(f"needs_review : {counts.get('needs_review', 0)}")
        self.stdout.write(f"Total time   : {time.perf_counter() - start:.0f}s")