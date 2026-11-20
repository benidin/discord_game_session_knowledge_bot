"""Tests for strict campaign.toml and overrides.toml validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from session_bot.ingest.overrides import (
    CampaignConfigError,
    PlayerMapping,
    load_campaign_config,
    load_overrides,
    resolve_character_name,
    resolve_character_names,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_example_campaign_toml_is_valid() -> None:
    cfg = load_campaign_config(REPO_ROOT / "config" / "examples" / "campaign.example.toml")
    assert cfg.campaign_id == "example-campaign"
    assert cfg.audience == "player"
    assert cfg.allowed_summary_styles == ("deep-session-notes", "player-recap")
    assert len(cfg.players) == 3
    assert "session-2099-01-01T00-00-00-000Z-test" in cfg.exclude_directories


@pytest.mark.parametrize(
    ("case_id", "toml_text"),
    [
        (
            "missing-campaign-id",
            """
            schema_version = 1
            campaign_name = "Test"
            capture_root = "/tmp/captures"
            audience = "player"
            allowed_summary_styles = ["deep-session-notes"]
            """,
        ),
        (
            "unknown-top-level",
            """
            schema_version = 1
            campaign_id = "test-game"
            campaign_name = "Test"
            capture_root = "/tmp/captures"
            audience = "player"
            allowed_summary_styles = ["deep-session-notes"]
            bogus = 42
            """,
        ),
        (
            "unknown-nested-player",
            """
            schema_version = 1
            campaign_id = "test-game"
            campaign_name = "Test"
            capture_root = "/tmp/captures"
            audience = "player"
            allowed_summary_styles = ["deep-session-notes"]

            [[players]]
            display_name = "Alex"
            character_name = "Kaelen"
            secret_gm_note = "nope"
            """,
        ),
        (
            "relative-capture-root",
            """
            schema_version = 1
            campaign_id = "test-game"
            campaign_name = "Test"
            capture_root = "relative/captures"
            audience = "player"
            allowed_summary_styles = ["deep-session-notes"]
            """,
        ),
        (
            "non-player-audience",
            """
            schema_version = 1
            campaign_id = "test-game"
            campaign_name = "Test"
            capture_root = "/tmp/captures"
            audience = "gm"
            allowed_summary_styles = ["deep-session-notes"]
            """,
        ),
        (
            "empty-allowed-styles",
            """
            schema_version = 1
            campaign_id = "test-game"
            campaign_name = "Test"
            capture_root = "/tmp/captures"
            audience = "player"
            allowed_summary_styles = []
            """,
        ),
        (
            "gm-style-in-allowlist",
            """
            schema_version = 1
            campaign_id = "test-game"
            campaign_name = "Test"
            capture_root = "/tmp/captures"
            audience = "player"
            allowed_summary_styles = ["deep-session-notes", "gm-notes"]
            """,
        ),
        (
            "bool-as-session-num",
            """
            schema_version = 1
            campaign_id = "test-game"
            campaign_name = "Test"
            capture_root = "/tmp/captures"
            audience = "player"
            allowed_summary_styles = ["deep-session-notes"]

            [[players]]
            display_name = "Alex"
            character_name = "Kaelen"
            from_session = true
            """,
        ),
        (
            "inverted-session-range",
            """
            schema_version = 1
            campaign_id = "test-game"
            campaign_name = "Test"
            capture_root = "/tmp/captures"
            audience = "player"
            allowed_summary_styles = ["deep-session-notes"]

            [[players]]
            display_name = "Alex"
            character_name = "Kaelen"
            from_session = 10
            to_session = 5
            """,
        ),
        (
            "player-missing-identity",
            """
            schema_version = 1
            campaign_id = "test-game"
            campaign_name = "Test"
            capture_root = "/tmp/captures"
            audience = "player"
            allowed_summary_styles = ["deep-session-notes"]

            [[players]]
            character_name = "Kaelen"
            """,
        ),
        (
            "exclude-dir-traversal",
            """
            schema_version = 1
            campaign_id = "test-game"
            campaign_name = "Test"
            capture_root = "/tmp/captures"
            audience = "player"
            allowed_summary_styles = ["deep-session-notes"]
            exclude_directories = ["../other"]
            """,
        ),
    ],
)
def test_unsafe_or_malformed_campaign_configs_are_rejected(
    tmp_path: Path, case_id: str, toml_text: str
) -> None:
    cfg_path = tmp_path / f"{case_id}.toml"
    cfg_path.write_text(toml_text, encoding="utf-8")
    with pytest.raises(CampaignConfigError):
        load_campaign_config(cfg_path)


def test_overrides_toml_validation_and_character_range_resolution(tmp_path: Path) -> None:
    ov_path = tmp_path / "overrides.toml"
    ov_path.write_text(
        """
        schema_version = 1

        [[entities]]
        kind = "npc"
        canonical_name = "Boss Skrawng"
        short_description = "Goblin leader in the ruins"
        aliases = [
            { alias = "Ball Strong", alias_kind = "asr_variant" },
            "Skrawng",
        ]
        first_session_num = 12
        last_session_num = 15

        [sessions."session-1"]
        session_num = 1
        title = "Arrival at the Keep"
        stopping_point = "Camped outside the gate"
        """,
        encoding="utf-8",
    )
    ov = load_overrides(ov_path)
    assert len(ov.entities) == 1
    assert ov.entities[0].entity_id == "npc-boss-skrawng"
    assert ov.entities[0].aliases[0].alias_kind == "asr_variant"
    assert ov.sessions["session-1"].stopping_point == "Camped outside the gate"

    bad_ov = tmp_path / "bad_overrides.toml"
    bad_ov.write_text(
        """
        schema_version = 1
        [[entities]]
        kind = "monster_spoiler"
        canonical_name = "Secret Boss"
        """,
        encoding="utf-8",
    )
    with pytest.raises(CampaignConfigError):
        load_overrides(bad_ov)

    players = (
        PlayerMapping(
            character_name="Lyra Vance",
            discord_user_id="222",
            display_name="Sam",
            from_session=1,
            to_session=24,
        ),
        PlayerMapping(
            character_name="Bramwell Oak",
            discord_user_id="222",
            display_name="Sam",
            from_session=25,
        ),
    )
    assert (
        resolve_character_name(players, discord_user_id="222", display_name="Other", session_num=10)
        == "Lyra Vance"
    )
    assert (
        resolve_character_name(players, discord_user_id="", display_name="sam", session_num=25)
        == "Bramwell Oak"
    )

    dual_pc = (
        PlayerMapping(character_name="Rodrick", discord_user_id="999", display_name="Benidin"),
        PlayerMapping(character_name="Aerethas", discord_user_id="999", display_name="Benidin"),
    )
    assert resolve_character_names(
        dual_pc, discord_user_id="999", display_name="Benidin", session_num=73
    ) == ("Rodrick", "Aerethas")
    assert (
        resolve_character_name(
            dual_pc, discord_user_id="999", display_name="Benidin", session_num=73
        )
        == "Rodrick / Aerethas"
    )
