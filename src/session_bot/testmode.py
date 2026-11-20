"""Stage 3 dry-run test answers: prove mention text arrives with Message Content Intent OFF,
without any corpus lookup or paid AI call.
"""

from __future__ import annotations

import discord

from session_bot.bounded import BoundedCaller
from session_bot.pipeline import AnswerRequest, AnswerResult

PREVIEW_CHARS = 100


async def stage3_answerer(request: AnswerRequest, caller: BoundedCaller) -> AnswerResult:
    """Zero-cost plumbing answerer for `--test-answers` dry-runs."""
    return AnswerResult("answer", _text(request.question))


def _text(question: str) -> str:
    if question.lower().startswith("long test"):
        # Exercises splitting and replies to later parts of a split answer.
        paragraphs = [f"Paragraph {n}. " + "Test filler text. " * 25 for n in range(1, 11)]
        return "Stage 3 long test answer.\n\n" + "\n\n".join(paragraphs)
    preview = discord.utils.escape_mentions(
        discord.utils.escape_markdown(question[:PREVIEW_CHARS])
    )
    more = "…" if len(question) > PREVIEW_CHARS else ""
    return (
        f'Stage 3 test mode. Received {len(question)} characters: "{preview}{more}". '
        "No corpus lookup or AI call was made."
    )
