from __future__ import annotations

from collections.abc import Callable

import pytest

from session_bot.config import ProfileError, load_profile, parse_profile
from tests.fakes import EXAMPLE_PROFILE, GUILD_ID, ROLE_ID, example_raw


def test_shipped_example_profile_is_valid_and_paid_mode_is_off() -> None:
    profile = load_profile(EXAMPLE_PROFILE)
    assert profile.paid_enabled is False
    assert profile.campaign_id == "example-campaign"
    assert profile.role_ids == {ROLE_ID}


def _set(table: str | None, key: str, value: object) -> Callable[[dict[str, object]], None]:
    def apply(raw: dict[str, object]) -> None:
        target = raw if table is None else raw[table]
        assert isinstance(target, dict)
        target[key] = value

    return apply


def _drop(table: str, key: str) -> Callable[[dict[str, object]], None]:
    def apply(raw: dict[str, object]) -> None:
        target = raw[table]
        assert isinstance(target, dict)
        del target[key]

    return apply


@pytest.mark.parametrize(
    ("change", "error"),
    [
        pytest.param(
            _drop("limits", "max_input_chars"), "missing limits.max_input_chars", id="missing-field"
        ),
        pytest.param(_set(None, "chat_mode", "x"), "unknown field", id="unknown-top-level-field"),
        pytest.param(_set("access", "user_ids", [1]), "unknown field", id="unknown-nested-field"),
        pytest.param(_set("access", "channel_ids", []), "channel_ids", id="empty-channels"),
        pytest.param(_set("access", "role_ids", []), "role_ids", id="empty-roles"),
        pytest.param(_set("access", "role_ids", [GUILD_ID]), "@everyone", id="everyone-role"),
        pytest.param(_set("limits", "max_paid_calls_per_request", 0), "positive", id="zero-limit"),
        pytest.param(_set("limits", "max_active_requests", True), "positive", id="bool-limit"),
        pytest.param(_set(None, "paid_enabled", "false"), "true or false", id="paid-as-string"),
        pytest.param(
            _set(None, "campaign_id", "bad campaign!"), "invalid format", id="invalid-campaign-id"
        ),
        pytest.param(
            _set(None, "state_path", "state.sqlite3"), "absolute", id="relative-state-path"
        ),
        pytest.param(
            _set("credentials", "openrouter_key", "sk-or-v1-" + "a" * 64),
            "invalid format",
            id="inline-secret",
        ),
        pytest.param(
            _set("credentials", "openrouter_key", "example-discord-token"),
            "must differ",
            id="shared-credential",
        ),
        pytest.param(
            _set("limits", "min_seconds_to_dispatch", 90),
            "min_seconds_to_dispatch",
            id="dispatch-margin-not-below-deadline",
        ),
        pytest.param(_set(None, "schema_version", 2), "schema_version", id="schema-version"),
        pytest.param(
            _set("model", "answer_model", "gpt; rm -rf"), "invalid format", id="malformed-model-id"
        ),
        pytest.param(
            _set("corpus", "corpus_path", "corpora/campaign.sqlite"),
            "absolute",
            id="relative-corpus-path",
        ),
        pytest.param(
            _set("corpus", "corpus_sha256", "abc123"),
            "invalid format",
            id="malformed-corpus-checksum",
        ),
        pytest.param(
            _set("model", "answer_temperature", "hot"), "from 0 to 2", id="temperature-not-a-number"
        ),
        pytest.param(
            _set("model", "classifier_temperature", 3), "from 0 to 2", id="temperature-out-of-range"
        ),
        pytest.param(
            _set("model", "answer_reasoning", "off"), "minimal, low", id="reasoning-unknown-effort"
        ),
    ],
)
def test_unsafe_or_malformed_profiles_are_rejected(
    change: Callable[[dict[str, object]], None], error: str
) -> None:
    raw = example_raw()
    change(raw)
    with pytest.raises(ProfileError, match=error):
        parse_profile(raw)


def test_temperature_can_be_left_out_per_model() -> None:
    raw = example_raw()
    _set("model", "answer_temperature", "omit")(raw)
    profile = parse_profile(raw)
    assert (profile.answer_temperature, profile.classifier_temperature) == (None, 0.1)
