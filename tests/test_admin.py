from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from session_bot.admin import main
from session_bot.state import AuditEntry, InvocationKey, StateStore
from tests.fakes import BOT_ID, CHANNEL_ID, EXAMPLE_PROFILE, GUILD_ID, START, USER_ID


def write_profile(tmp_path: Path, state_path: Path) -> Path:
    text = EXAMPLE_PROFILE.read_text(encoding="utf-8").replace(
        '"/var/lib/discord-session-kb/example-campaign/state/state.sqlite3"',
        f'"{state_path}"',
    )
    path = tmp_path / "profile.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_validate_reports_valid_profile_without_state_db(tmp_path: Path, capsys: object) -> None:
    profile = write_profile(tmp_path, tmp_path / "missing.sqlite3")
    assert main(["--profile", str(profile), "validate"]) == 0


def test_forget_needs_confirmation_and_deletes_only_that_conversation(tmp_path: Path) -> None:
    state_path = tmp_path / "state.sqlite3"
    store = StateStore.open(state_path)
    for question_id, answer_id in ((1, 101), (2, 102)):
        turn = store.save_turn(
            guild_id=GUILD_ID,
            channel_id=CHANNEL_ID,
            question_message_id=question_id,
            question="q",
            answer="a",
            parent=None,
            now=START,
        )
        store.record_posted(turn, [answer_id], START)
    store.close()
    profile = write_profile(tmp_path, state_path)

    assert main(["--profile", str(profile), "forget", "101"]) == 1
    store = StateStore.open(state_path)
    assert store.conversation_for_message(101) is not None
    store.close()

    assert main(["--profile", str(profile), "forget", "101", "--yes"]) == 0
    store = StateStore.open(state_path)
    assert store.conversation_for_message(101) is None
    assert store.conversation_for_message(1) is None
    assert store.conversation_for_message(102) is not None
    store.close()


def test_forget_does_not_create_a_missing_state_database(tmp_path: Path) -> None:
    state_path = tmp_path / "missing.sqlite3"
    profile = write_profile(tmp_path, state_path)
    assert main(["--profile", str(profile), "forget", "101", "--yes"]) == 2
    assert not state_path.exists()


def test_purge_expired_cli_deletes_expired_conversations_audits_reports_and_metadata(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state_path = tmp_path / "state.sqlite3"
    store = StateStore.open(state_path)
    now = datetime.now(UTC)
    old = now - timedelta(days=90)
    aged_meta = now - timedelta(days=20)
    recent = now - timedelta(days=5)

    for q_id, a_id, when in ((1, 101, old), (2, 102, recent)):
        turn = store.save_turn(
            guild_id=GUILD_ID,
            channel_id=CHANNEL_ID,
            question_message_id=q_id,
            question="q",
            answer="a",
            parent=None,
            now=when,
        )
        store.record_posted(turn, [a_id], when)
        store.record_audit(
            AuditEntry(
                GUILD_ID,
                CHANNEL_ID,
                q_id,
                USER_ID,
                "q",
                "answer",
                "ok",
                conversation_id=turn.conversation_id,
            ),
            when,
        )
        store.add_report(
            guild_id=GUILD_ID,
            channel_id=CHANNEL_ID,
            reporter_id=USER_ID,
            answer_message_id=a_id,
            turn=turn,
            reason="flag",
            now=when,
        )

    old_inv = store.claim_invocation(InvocationKey(BOT_ID, GUILD_ID, CHANNEL_ID, 10), USER_ID, old)
    recent_inv = store.claim_invocation(
        InvocationKey(BOT_ID, GUILD_ID, CHANNEL_ID, 11), USER_ID, recent
    )
    assert old_inv is not None
    assert recent_inv is not None
    att = store.begin_attempt(old_inv, "answer", 5, old)
    assert att is not None
    store.finish_attempt(att, "completed", old)
    store.set_invocation_status(old_inv, "completed", aged_meta)
    store.set_invocation_status(recent_inv, "completed", recent)
    store.close()

    profile = write_profile(tmp_path, state_path)
    profile.write_text(
        profile.read_text(encoding="utf-8").replace("metadata_days = 60", "metadata_days = 7"),
        encoding="utf-8",
    )

    assert main(["--profile", str(profile), "purge-expired"]) == 0
    out = capsys.readouterr().out
    assert "1 conversation(s), 1 audit record(s), 1 report(s), and 1 invocation(s)" in out

    store = StateStore.open(state_path)
    assert store.conversation_for_message(101) is None
    assert store.conversation_for_message(102) is not None
    assert store.invocation_status(old_inv) is None
    assert store.invocation_status(recent_inv) == "completed"
    assert len(store.audit_log(now, 50)) == 2
    store.close()
