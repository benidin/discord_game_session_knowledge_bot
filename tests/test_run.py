from __future__ import annotations

from pathlib import Path

import pytest

from session_bot.__main__ import main
from session_bot.credentials import CredentialError, read_credential
from tests.fakes import EXAMPLE_PROFILE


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
