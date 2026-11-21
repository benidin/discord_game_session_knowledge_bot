from __future__ import annotations

import asyncio
import dataclasses
from pathlib import Path
from typing import Any

import pytest

from session_bot.__main__ import main, serve
from session_bot.answering import SessionAnswerEngine
from session_bot.credentials import CredentialError, read_credential
from session_bot.knowledge.corpus import CorpusInfo
from tests.fakes import EXAMPLE_PROFILE, make_profile


@pytest.mark.parametrize(
    ("flags", "credentials", "error"),
    [
        pytest.param([], {"example-discord-token"}, "credential error", id="no-openrouter-key"),
        pytest.param(
            [],
            {"example-discord-token", "example-openrouter-key"},
            "corpus error",
            id="corpus-missing",
        ),
        pytest.param(["--test-answers"], set(), "credential error", id="no-discord-token"),
    ],
)
def test_bot_refuses_to_start_without_its_credentials_and_corpus(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    flags: list[str],
    credentials: set[str],
    error: str,
) -> None:
    creds = tmp_path / "creds"
    creds.mkdir()
    for name in credentials:
        (creds / name).write_text("fake-token-for-tests", encoding="utf-8")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(creds))
    assert main(["--profile", str(EXAMPLE_PROFILE), *flags]) == 2
    assert error in capsys.readouterr().err


def test_credential_with_paste_markers_is_rejected_without_revealing_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "token").write_text("\x1b[200~fake.token-value\x1b[201~\n", encoding="utf-8")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    with pytest.raises(CredentialError, match="control characters") as failure:
        read_credential("token")
    assert "fake.token-value" not in str(failure.value)


def test_serve_wires_session_answer_engine_when_corpus_is_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3

    captured: list[Any] = []

    class FakeClient:
        def __init__(self, profile: Any) -> None:
            self.pipeline: Any = None
            captured.append(self)

        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def start(self, token: str) -> None:
            return None

    monkeypatch.setattr("session_bot.__main__.SessionBotClient", FakeClient)
    profile = make_profile(tmp_path / "state.db")
    profile = dataclasses.replace(profile, paid_enabled=False)
    con = sqlite3.connect(":memory:", check_same_thread=False)
    info = CorpusInfo(
        path=tmp_path / "c.sqlite",
        sha256="a" * 64,
        campaign_id=profile.campaign_id,
        campaign_name="Example Campaign",
        audience="player",
        allowed_styles=("deep-session-notes",),
        schema_version=1,
        policy_version=1,
        session_count=0,
        earliest_session_num=None,
        latest_session_num=None,
        built_at_utc="2026-11-20T00:00:00Z",
    )
    asyncio.run(serve(profile, "fake-discord-token", "fake-openrouter-key", (con, info)))
    assert len(captured) == 1
    assert isinstance(captured[0].pipeline._s.answerer, SessionAnswerEngine)
