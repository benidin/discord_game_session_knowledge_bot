from __future__ import annotations

from pathlib import Path

import pytest

from session_bot.gate import GateDecision, gate, question_text
from tests.fakes import BOT_ID, make_message, make_profile


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        pytest.param({}, GateDecision.ADMIT, id="role-member-mentions-bot"),
        pytest.param({"author_role_ids": frozenset()}, GateDecision.DENY, id="no-role"),
        pytest.param({"author_role_ids": frozenset({1})}, GateDecision.DENY, id="other-role"),
        pytest.param({"author_is_bot": True}, GateDecision.IGNORE, id="other-bot"),
        pytest.param({"webhook_id": 7}, GateDecision.IGNORE, id="webhook"),
        pytest.param({"author_id": BOT_ID}, GateDecision.IGNORE, id="itself"),
        pytest.param({"guild_id": None}, GateDecision.IGNORE, id="dm"),
        pytest.param({"guild_id": 9}, GateDecision.IGNORE, id="other-guild"),
        pytest.param({"channel_id": 9}, GateDecision.IGNORE, id="other-channel"),
        pytest.param(
            {"channel_id": 9, "author_role_ids": frozenset()},
            GateDecision.IGNORE,
            id="no-role-in-other-channel-stays-silent",
        ),
        pytest.param(
            {"mentioned_user_ids": frozenset(), "reference_message_id": 5},
            GateDecision.IGNORE,
            id="unmentioned-reply",
        ),
    ],
)
def test_gate(tmp_path: Path, overrides: dict[str, object], expected: GateDecision) -> None:
    profile = make_profile(tmp_path / "state.sqlite3")
    assert gate(make_message(**overrides), profile) is expected


def test_question_text_strips_only_this_bot_mentions() -> None:
    msg = make_message(f"<@!{BOT_ID}> what about <@999999>?")
    assert question_text(msg, BOT_ID) == "what about <@999999>?"
