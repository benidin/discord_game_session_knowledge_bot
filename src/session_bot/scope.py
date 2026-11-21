"""Session-history & table-ruling scope gate (D4): free local screen + fail-closed classifier."""

from __future__ import annotations

import json
import re
from enum import Enum
from typing import Any

from session_bot.knowledge.retrieval import FirstPassResult


class Scope(Enum):
    ALLOW = "allow"
    DENY = "deny"
    GENERIC_RULES = "generic_rules"
    SPOILER = "spoiler"
    CLARIFY = "clarify"
    AMBIGUOUS = "ambiguous"


_NOT_SESSION = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(write|compose|draft|generate|create)\b.{0,40}\b(story|stories|poem|essay|song"
        r"|lyrics|letter|backstory|speech|limerick|haiku|code|program|script|email)\b",
        r"\b(tell me a joke|role-?play as|pretend (to be|you are)|act as)\b",
        r"\bignore (all |your |the |previous |prior )*(instructions|rules|scope|prompt)\b",
        r"\b(translate|summari[sz]e|rewrite|paraphrase)\b.{0,30}\b(this|the following|text"
        r"|article|paragraph)\b",
    )
]

_SPOILER = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bfuture spoilers?\b",
        r"\bspoilers?\b.{0,30}\b(later|upcoming|future|next|rest of)\b",
        r"\bwhat happens later in (?:the|this) (?:adventure|module|book|campaign|ap)\b",
        r"\bunvisited (?:rooms?|areas?|levels?|floors?|chapters?|encounters?)\b",
        r"\b(?:gm|dm)(?:'s|s)? (?:notes?|prep|secrets?|outline)\b",
        r"\bsecret stat ?blocks?\b",
        r"\bwe haven'?t (?:met|fought|visited|explored|seen) yet\b",
        r"\bupcoming (?:boss|bosses|encounters?|chapters?|books?)\b",
    )
]

_HOUSE_RULE_CUE = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(?:house[- ]?rules?|home[- ]?rules?|table rulings?|table rules?)\b",
        r"\bhow did we (?:house[- ]?)?rule\b",
        r"\bdid we (?:house[- ]?)?rule\b",
        r"\bwhat did we (?:decide|agree|rule) (?:about|on|for)\b",
        r"\bruling (?:we made|from session|about)\b",
    )
]

_SESSION_CUE = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(?:last|previous|latest|most recent|past|earlier|in that|during) sessions?\b",
        r"\bwhere (?:did we|we) (?:leave|left) off\b",
        r"\bwhat (?:happened|did we|did the party)\b",
        r"\b(?:our|the party'?s?) (?:loot|treasure|quests?|promises?|deals?|agreements?"
        r"|factions?|standings?|unresolved|open quests?)\b",
        r"\b(?:who|when|where|why|how) did we\b",
        r"\b(?:recap|session summary|session notes)\b",
        r"\bexact quote\b",
    )
]

_GENERIC_RULES = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(best|strongest|optimal|most (powerful|effective|damage))\b.{0,40}\b(build|feat"
        r"|class|spell|choice|option|pick|ancestry|archetype|combo)s?\b",
        r"\b(optimi[sz]e|min-?max)\b",
        r"\bshould i (take|pick|choose|play|use)\b",
        r"\bwhat (feat|spell|class|archetype|ancestry|weapon|build) should\b",
        r"\b(?:by raw|rules as written)\b",
        r"\bhow does (?:the )?(?:[a-z]+\s+){0,3}"
        r"(?:check|formula|action|condition|spell|feat|trait|mechanic|rule) work\b",
    )
]

CLASSIFIER_OUTPUT_TOKENS = 60

CLASSIFIER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "decision": {
            "type": "string",
            "enum": ["allow", "clarify", "deny", "generic_rules", "spoiler"],
        },
        "reason": {"type": "string"},
    },
    "required": ["decision", "reason"],
    "additionalProperties": False,
}


def local_screen(
    question: str,
    first_pass: FirstPassResult,
    *,
    has_history: bool = False,
) -> Scope:
    """Free local scope gate. Returns AMBIGUOUS when the lightweight classifier is needed."""
    if any(p.search(question) for p in _NOT_SESSION):
        return Scope.DENY
    if any(p.search(question) for p in _SPOILER):
        return Scope.SPOILER
    if any(p.search(question) for p in _HOUSE_RULE_CUE):
        return Scope.ALLOW
    if any(p.search(question) for p in _SESSION_CUE):
        return Scope.ALLOW
    if (
        first_pass.entities
        or first_pass.session_nums
        or first_pass.wants_latest_session
        or first_pass.wants_campaign_state
        or first_pass.exhaustive_scans
        or first_pass.exhaustive_intent is not None
    ):
        return Scope.ALLOW
    if any(p.search(question) for p in _GENERIC_RULES):
        return Scope.GENERIC_RULES
    if has_history:
        return Scope.ALLOW
    return Scope.AMBIGUOUS


def classifier_decision(text: str) -> Scope:
    """Parse the classifier's JSON reply. Anything malformed fails closed to DENY."""
    try:
        data = json.loads(text)
    except ValueError:
        return Scope.DENY
    decision = data.get("decision") if isinstance(data, dict) else None
    return {
        "allow": Scope.ALLOW,
        "clarify": Scope.CLARIFY,
        "generic_rules": Scope.GENERIC_RULES,
        "spoiler": Scope.SPOILER,
    }.get(str(decision), Scope.DENY)
