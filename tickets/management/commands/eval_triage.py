"""
Eval: run the REAL AI on labelled tickets and measure accuracy.
Usage:
    python manage.py eval_triage            # all cases
    python manage.py eval_triage --limit 3  # first 3 only (quick check)
"""
import json
import time
from pathlib import Path

from django.core.management.base import BaseCommand

from tickets.ai import classify_ticket_text, describe_provider

# eval_triage.py -> commands -> management -> tickets
CASES_FILE = Path(__file__).resolve().parents[2] / "evals" / "triage_cases.json"


class Command(BaseCommand):
    help = "Measure AI triage accuracy on a labelled set of tickets."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=None,
                            help="Only run the first N cases")

    def handle(self, *args, **options):
        cases = json.loads(CASES_FILE.read_text(encoding="utf-8"))
        if options["limit"]:
            cases = cases[: options["limit"]]

        total = len(cases)
        self.stdout.write(f"Provider: {describe_provider()} | cases: {total}\n")
        category_ok = urgency_ok = both_ok = failed = 0
        start = time.perf_counter()

        for i, case in enumerate(cases, start=1):
            t0 = time.perf_counter()
            # the SAME function production uses -> we measure the real prompt
            result = classify_ticket_text(case["title"], case["description"])
            secs = time.perf_counter() - t0
            expected = f"{case['category']}/{case['urgency']}"

            if result is None:
                failed += 1
                self.stdout.write(self.style.ERROR(
                    f"[{i}] FAIL  {secs:5.1f}s  {case['title']}  -> no answer (expected {expected})"
                ))
                continue

            cat_right = result.category == case["category"]
            urg_right = result.urgency == case["urgency"]
            category_ok += cat_right      # True counts as 1, False as 0
            urgency_ok += urg_right
            both_ok += cat_right and urg_right

            got = f"{result.category}/{result.urgency}"
            line = f"[{i}] {{}}  {secs:5.1f}s  {case['title']}  -> {got} (expected {expected})"
            if cat_right and urg_right:
                self.stdout.write(self.style.SUCCESS(line.format("OK  ")))
            else:
                self.stdout.write(self.style.WARNING(line.format("MISS")))

        elapsed = time.perf_counter() - start

        def pct(n):
            return f"{n}/{total} = {n / total:.0%}"

        self.stdout.write("\n===== RESULTS =====")
        self.stdout.write(f"Category accuracy : {pct(category_ok)}")
        self.stdout.write(f"Urgency accuracy  : {pct(urgency_ok)}")
        self.stdout.write(f"Both correct      : {pct(both_ok)}")
        self.stdout.write(f"AI failures (None): {failed}")
        self.stdout.write(f"Total time        : {elapsed:.0f}s ({elapsed / total:.1f}s per ticket)")