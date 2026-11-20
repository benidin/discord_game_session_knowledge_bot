from __future__ import annotations

import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest

from session_bot.state import (
    AuditEntry,
    InvocationKey,
    StateError,
    StateStore,
    TurnRef,
)
from tests.fakes import BOT_ID, CHANNEL_ID, GUILD_ID, START, USER_ID

KEY = InvocationKey(BOT_ID, GUILD_ID, CHANNEL_ID, 42)


def test_message_claim_survives_restart(tmp_path: Path) -> None:
    path = tmp_path / "state.sqlite3"
    store = StateStore.open(path)
    assert store.claim_invocation(KEY, USER_ID, START) is not None
    store.close()

    store = StateStore.open(path)
    assert store.claim_invocation(KEY, USER_ID, START) is None
    store.close()


def _garbage(path: Path) -> None:
    path.write_bytes(b"not a sqlite database" * 100)


def _future_schema(path: Path) -> None:
    StateStore.open(path).close()
    conn = sqlite3.connect(path)
    conn.execute("UPDATE meta SET value = '99' WHERE key = 'schema_version'")
    conn.commit()
    conn.close()


def _foreign_database(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE something_else (x)")
    conn.close()


@pytest.mark.parametrize("damage", [_garbage, _future_schema, _foreign_database])
def test_unusable_state_fails_closed(tmp_path: Path, damage: object) -> None:
    path = tmp_path / "state.sqlite3"
    assert callable(damage)
    damage(path)
    with pytest.raises(StateError):
        StateStore.open(path)


def test_restart_marks_cut_off_work_without_replaying_it(tmp_path: Path) -> None:
    store = StateStore.open(tmp_path / "state.sqlite3")
    running = store.claim_invocation(KEY, USER_ID, START)
    assert running is not None
    store.set_invocation_status(running, "running", START)
    finished = store.begin_attempt(running, "classifier", 5, START)
    assert finished is not None
    store.finish_attempt(finished, "completed", START)
    assert store.begin_attempt(running, "answer", 5, START) is not None

    assert store.recover_after_restart(START) == (1, 1)
    assert store.invocation_status(running) == "interrupted"
    assert store.attempts_for(running) == [("classifier", "completed"), ("answer", "unknown")]
    store.close()


def test_answer_lookup_is_scoped_to_channel_and_rolling_expiry(tmp_path: Path) -> None:
    store = StateStore.open(tmp_path / "state.sqlite3")
    first = store.save_turn(
        guild_id=GUILD_ID,
        channel_id=CHANNEL_ID,
        question_message_id=1,
        question="q1",
        answer="a1",
        parent=None,
        now=START,
    )
    store.record_posted(first, [101], START)

    assert store.find_answer_turn(GUILD_ID, CHANNEL_ID, 101, START) == first
    assert store.find_answer_turn(GUILD_ID, CHANNEL_ID + 1, 101, START) is None
    assert store.find_answer_turn(GUILD_ID + 1, CHANNEL_ID, 101, START) is None

    later = START + timedelta(days=40)
    second = store.save_turn(
        guild_id=GUILD_ID,
        channel_id=CHANNEL_ID,
        question_message_id=2,
        question="q2",
        answer="a2",
        parent=first,
        now=later,
    )
    store.record_posted(second, [102], later)
    renewed_window = START + timedelta(days=80)
    assert store.find_answer_turn(GUILD_ID, CHANNEL_ID, 101, renewed_window) == first

    after_expiry = later + timedelta(days=62)
    assert store.find_answer_turn(GUILD_ID, CHANNEL_ID, 101, after_expiry) is None
    assert store.find_answer_turn(GUILD_ID, CHANNEL_ID, 102, after_expiry) is None
    store.close()


def test_branch_is_root_plus_recent_ancestors_and_never_siblings(tmp_path: Path) -> None:
    store = StateStore.open(tmp_path / "state.sqlite3")

    def turn(n: int, parent: TurnRef | None) -> TurnRef:
        return store.save_turn(
            guild_id=GUILD_ID,
            channel_id=CHANNEL_ID,
            question_message_id=n,
            question=f"q{n}",
            answer=f"a{n}",
            parent=parent,
            now=START,
            evidence_ids=(f"S73-E{n:03d}",),
        )

    chain = [turn(0, None)]
    for n in range(1, 9):
        chain.append(turn(n, chain[-1]))
    turn(99, chain[2])  # sibling branch off turn 2

    assert [t.question for t in store.branch(chain[8], 3)] == ["q0", "q6", "q7", "q8"]
    assert store.branch(chain[8], 3)[-1].evidence_ids == ("S73-E008",)
    assert [t.question for t in store.branch(chain[1], 6)] == ["q0", "q1"]
    assert store.branch(TurnRef(chain[8].turn_id, chain[8].conversation_id + 1), 6) == []
    store.close()


def audit_entry(message_id: int, conversation_id: int | None = None) -> AuditEntry:
    return AuditEntry(
        GUILD_ID,
        CHANNEL_ID,
        message_id,
        USER_ID,
        "q",
        "refusal",
        "x",
        conversation_id=conversation_id,
    )


def test_forget_also_deletes_the_conversations_audit_records_and_reports(tmp_path: Path) -> None:
    store = StateStore.open(tmp_path / "state.sqlite3")
    turn = store.save_turn(
        guild_id=GUILD_ID,
        channel_id=CHANNEL_ID,
        question_message_id=1,
        question="q",
        answer="a",
        parent=None,
        now=START,
    )
    store.record_audit(audit_entry(1), START)
    store.record_audit(audit_entry(2, turn.conversation_id), START)
    store.record_audit(audit_entry(3), START)
    store.add_report(
        guild_id=GUILD_ID,
        channel_id=CHANNEL_ID,
        reporter_id=USER_ID,
        answer_message_id=101,
        turn=turn,
        reason="wrong",
        now=START,
    )

    store.forget_conversation(turn.conversation_id)
    assert [(r["type"], r["message_id"]) for r in store.audit_log(START, 50)] == [("question", 3)]
    store.close()


def test_audit_records_expire_and_can_be_purged(tmp_path: Path) -> None:
    store = StateStore.open(tmp_path / "state.sqlite3")
    store.record_audit(audit_entry(1), START)
    store.add_report(
        guild_id=GUILD_ID,
        channel_id=CHANNEL_ID,
        reporter_id=USER_ID,
        answer_message_id=101,
        turn=None,
        reason="wrong",
        now=START,
    )
    later = START + timedelta(days=62)
    assert len(store.audit_log(START + timedelta(days=60), 50)) == 2
    assert store.audit_log(later, 50) == []
    assert store.purge_expired_audit(later) == (1, 1)
    store.close()
