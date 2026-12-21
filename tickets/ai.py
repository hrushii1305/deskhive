import logging
import os
from typing import Literal

import ollama
from pydantic import BaseModel, ValidationError

logger = logging.getLogger(__name__)

AI_MODEL = os.getenv("AI_MODEL", "qwen3.5:4b")   # model name from env, with a local default


class TicketTriage(BaseModel):
    """The contract: the only shape of answer we accept from the AI."""
    category: Literal["technical", "billing", "account", "general"]
    urgency: Literal["low", "medium", "high"]


SYSTEM_PROMPT = """You are a ticket-sorting assistant for a helpdesk.
Read the ticket and decide its category and urgency.

Categories:
- technical: something is broken or showing errors, on ANY page, even billing pages
- billing: charges, payments, refunds, invoices (when nothing is broken)
- account: login, password, profile, adding or removing users
- general: how-to questions and anything else

Urgency:
- high: the customer is blocked, something important is broken, or money was taken wrongly
- medium: a real problem, but the customer can still work
- low: questions, requests, nice-to-haves

Reply in JSON."""


def classify_ticket_text(title: str, description: str) -> TicketTriage | None:
    """
    Ask the AI to classify a ticket.
    Returns a validated TicketTriage, or None if anything goes wrong.
    Never raises: the AI is a helper, not a gatekeeper.
    """
    client = ollama.Client(timeout=120)
    ticket_text = f"Title: {title}\n\nDescription: {description}"

    try:
        response = client.chat(
            model=AI_MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": ticket_text},
            ],
            format=TicketTriage.model_json_schema(),   # guide the shape
            options={"temperature": 0},
            think=False,
            keep_alive="30m",
        )
    except Exception as exc:                            # Ollama down, timeout, network error
        logger.warning("AI call failed: %s", exc)
        return None

    text = response["message"]["content"]
    try:
        result = TicketTriage.model_validate_json(text)   # check the shape
    except ValidationError:
        logger.warning("AI returned invalid answer: %s", text)
        return None

    logger.info(
        "AI triage: %s/%s (input=%s output=%s tokens)",
        result.category, result.urgency,
        response.get("prompt_eval_count"), response.get("eval_count"),
    )
    return result