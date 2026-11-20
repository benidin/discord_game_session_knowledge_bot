from __future__ import annotations

from pathlib import Path

from session_bot.admin import main
from session_bot.state import StateStore
from tests.fakes import CHANNEL_ID, EXAMPLE_PROFILE, GUILD_ID, START


def write_profile(tmp_path: Path, state_path: Path) -> Path:
    text = EXAMPLE_PROFILE.read_text(encoding="utf-8").replace(
        '"/var/lib/discord-session-kb/example-campaign/state/state.sqlite3"',
        f'"{state_path}"',
    )
    path = tmp_path / "profile.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_validate_reports_valid_profile_without_state_db(
    tmp_path: Path, capsys: object
) -> None:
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
