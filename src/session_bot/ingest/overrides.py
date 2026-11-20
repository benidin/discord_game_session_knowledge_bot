"""Strict TOML parsers for campaign.toml and overrides.toml."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from session_bot.knowledge.schema import (
    AUDIENCE_PLAYER,
    DISALLOWED_PLAYER_STYLES,
    SCHEMA_VERSION,
    VALID_ALIAS_KINDS,
    VALID_ENTITY_KINDS,
    VALID_EVENT_CATEGORIES,
    VALID_EVENT_STATUSES,
    VALID_REVIEW_STATES,
)

_CAMPAIGN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_DIGITS_RE = re.compile(r"^[0-9]{1,32}$")
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_VALID_REASONING_EFFORTS = frozenset({"none", "minimal", "low", "medium", "high"})
DEFAULT_EXTRACTION_MODEL = "google/gemini-3.8-flash"


class CampaignConfigError(ValueError):
    """Raised when campaign.toml or overrides.toml fails strict validation."""


@dataclass(frozen=True)
class PlayerMapping:
    character_name: str
    discord_user_id: str | None = None
    display_name: str | None = None
    aliases: tuple[str, ...] = ()
    from_session: int | None = None
    to_session: int | None = None


@dataclass(frozen=True)
class SessionOverride:
    session_id: str
    session_num: int | None = None
    title: str | None = None
    exclude: bool = False
    stopping_point: str | None = None


@dataclass(frozen=True)
class ExtractionConfig:
    model: str = DEFAULT_EXTRACTION_MODEL
    reasoning_effort: str | None = "low"
    temperature: float | None = None
    max_output_tokens: int = 8192
    max_chunk_chars: int = 40_000
    max_chunks_per_session: int = 8


@dataclass(frozen=True)
class CampaignConfig:
    schema_version: int
    campaign_id: str
    campaign_name: str
    capture_root: Path
    audience: str
    allowed_summary_styles: tuple[str, ...]
    exclude_directories: frozenset[str] = field(default_factory=frozenset)
    players: tuple[PlayerMapping, ...] = ()
    session_overrides: dict[str, SessionOverride] = field(default_factory=dict)
    extraction: ExtractionConfig = field(default_factory=ExtractionConfig)


@dataclass(frozen=True)
class AliasOverride:
    alias: str
    alias_kind: str = "spelling"


@dataclass(frozen=True)
class EntityOverride:
    entity_id: str
    kind: str
    canonical_name: str
    short_description: str = ""
    aliases: tuple[AliasOverride, ...] = ()
    first_session_num: int | None = None
    last_session_num: int | None = None
    replaces: tuple[str, ...] = ()


@dataclass(frozen=True)
class EventOverride:
    event_id: str
    status: str | None = None
    category: str | None = None
    summary: str | None = None
    review_state: str | None = None
    exclude: bool = False
    add_entities: tuple[str, ...] = ()


@dataclass(frozen=True)
class OverridesConfig:
    schema_version: int = SCHEMA_VERSION
    entities: tuple[EntityOverride, ...] = ()
    sessions: dict[str, SessionOverride] = field(default_factory=dict)
    events: dict[str, EventOverride] = field(default_factory=dict)


class _Table:
    """Consuming view over a TOML dict that fails closed on unknown keys or bad types."""

    def __init__(self, raw: dict[str, Any], where: str) -> None:
        self._raw = dict(raw)
        self._where = where

    def pop_optional(self, key: str) -> Any:
        return self._raw.pop(key, None)

    def pop_required(self, key: str) -> Any:
        if key not in self._raw:
            raise CampaignConfigError(f"missing {self._loc(key)}")
        return self._raw.pop(key)

    def text(
        self,
        key: str,
        *,
        required: bool = True,
        pattern: re.Pattern[str] | None = None,
    ) -> str | None:
        val = self.pop_required(key) if required else self.pop_optional(key)
        if val is None:
            return None
        if not isinstance(val, str) or not val.strip():
            raise CampaignConfigError(f"{self._loc(key)} must be a non-empty string")
        cleaned = val.strip()
        if pattern is not None and not pattern.fullmatch(cleaned):
            raise CampaignConfigError(f"{self._loc(key)} has invalid format")
        return cleaned

    def positive_int(self, key: str, *, required: bool = True) -> int | None:
        val = self.pop_required(key) if required else self.pop_optional(key)
        if val is None:
            return None
        if type(val) is not int or val <= 0:
            raise CampaignConfigError(f"{self._loc(key)} must be a positive integer")
        return val

    def optional_float(
        self,
        key: str,
        *,
        min_value: float = 0.0,
        max_value: float = 2.0,
    ) -> float | None:
        val = self.pop_optional(key)
        if val is None:
            return None
        if isinstance(val, bool) or not isinstance(val, int | float):
            raise CampaignConfigError(f"{self._loc(key)} must be a number")
        fval = float(val)
        if fval < min_value or fval > max_value:
            raise CampaignConfigError(
                f"{self._loc(key)} must be between {min_value:g} and {max_value:g}"
            )
        return fval

    def subtable(self, key: str) -> _Table | None:
        val = self.pop_optional(key)
        if val is None:
            return None
        if not isinstance(val, dict):
            raise CampaignConfigError(f"{self._loc(key)} must be a table")
        return _Table(val, self._loc(key))

    def flag(self, key: str, *, default: bool = False) -> bool:
        val = self.pop_optional(key)
        if val is None:
            return default
        if not isinstance(val, bool):
            raise CampaignConfigError(f"{self._loc(key)} must be a boolean")
        return val

    def text_list(self, key: str, *, required: bool = False, non_empty: bool = False) -> list[str]:
        val = self.pop_required(key) if required else self.pop_optional(key)
        if val is None:
            return []
        if not isinstance(val, list):
            raise CampaignConfigError(f"{self._loc(key)} must be a list of strings")
        out: list[str] = []
        for idx, item in enumerate(val):
            if not isinstance(item, str) or not item.strip():
                raise CampaignConfigError(f"{self._loc(key)}[{idx}] must be a non-empty string")
            out.append(item.strip())
        if non_empty and not out:
            raise CampaignConfigError(f"{self._loc(key)} must not be empty")
        return out

    def table_list(self, key: str) -> list[_Table]:
        val = self.pop_optional(key)
        if val is None:
            return []
        if not isinstance(val, list):
            raise CampaignConfigError(f"{self._loc(key)} must be a list of tables")
        out: list[_Table] = []
        for idx, item in enumerate(val):
            if not isinstance(item, dict):
                raise CampaignConfigError(f"{self._loc(key)}[{idx}] must be a table")
            out.append(_Table(item, f"{self._loc(key)}[{idx}]"))
        return out

    def subtable_map(self, key: str) -> dict[str, _Table]:
        val = self.pop_optional(key)
        if val is None:
            return {}
        if not isinstance(val, dict):
            raise CampaignConfigError(f"{self._loc(key)} must be a table")
        out: dict[str, _Table] = {}
        for subkey, item in val.items():
            if not isinstance(item, dict):
                raise CampaignConfigError(f"{self._loc(key)}.{subkey} must be a table")
            out[subkey] = _Table(item, f"{self._loc(key)}.{subkey}")
        return out

    def ensure_consumed(self) -> None:
        if self._raw:
            unknown = ", ".join(sorted(self._raw))
            raise CampaignConfigError(f"unknown field(s) at {self._where}: {unknown}")

    def _loc(self, key: str) -> str:
        return f"{self._where}.{key}" if self._where else key


def slugify_id(name: str) -> str:
    slug = _SLUG_RE.sub("-", name.strip().lower()).strip("-")
    return slug or "entity"


def _load_toml(path: Path) -> _Table:
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CampaignConfigError(f"cannot read {path}: {exc}") from None
    try:
        parsed = tomllib.loads(raw_text)
    except tomllib.TOMLDecodeError as exc:
        raise CampaignConfigError(f"invalid TOML in {path}: {exc}") from None
    return _Table(parsed, path.name)


def _parse_session_override(
    session_id: str, tbl: _Table, *, allow_stopping: bool
) -> SessionOverride:
    session_num = tbl.positive_int("session_num", required=False)
    title = tbl.text("title", required=False)
    exclude = tbl.flag("exclude", default=False)
    stopping_point = tbl.text("stopping_point", required=False) if allow_stopping else None
    tbl.ensure_consumed()
    return SessionOverride(
        session_id=session_id,
        session_num=session_num,
        title=title,
        exclude=exclude,
        stopping_point=stopping_point,
    )


def load_campaign_config(path: Path) -> CampaignConfig:
    """Parse and strictly validate a campaign.toml file."""
    root = _load_toml(path)

    schema_version = root.positive_int("schema_version")
    assert schema_version is not None
    if schema_version != SCHEMA_VERSION:
        raise CampaignConfigError(
            f"unsupported schema_version {schema_version} (expected {SCHEMA_VERSION})"
        )

    campaign_id = root.text("campaign_id", pattern=_CAMPAIGN_ID_RE)
    assert campaign_id is not None
    campaign_name = root.text("campaign_name")
    assert campaign_name is not None

    capture_raw = root.text("capture_root")
    assert capture_raw is not None
    capture_root = Path(capture_raw)
    if not capture_root.is_absolute():
        raise CampaignConfigError("capture_root must be an absolute path")

    audience = root.text("audience")
    assert audience is not None
    if audience != AUDIENCE_PLAYER:
        raise CampaignConfigError(
            f"unsupported audience {audience!r}; only {AUDIENCE_PLAYER!r} is allowed"
        )

    allowed_styles = root.text_list("allowed_summary_styles", required=True, non_empty=True)
    for style in allowed_styles:
        if style.lower() in DISALLOWED_PLAYER_STYLES:
            raise CampaignConfigError(
                f"summary style {style!r} is forbidden in a player-facing campaign"
            )

    exclude_dirs_list = root.text_list("exclude_directories", required=False)
    for dname in exclude_dirs_list:
        if "/" in dname or "\\" in dname or dname in {".", ".."}:
            raise CampaignConfigError(
                f"exclude_directories entry {dname!r} must be a single directory name"
            )

    players: list[PlayerMapping] = []
    for ptbl in root.table_list("players"):
        discord_user_id = ptbl.text("discord_user_id", required=False, pattern=_DIGITS_RE)
        display_name = ptbl.text("display_name", required=False)
        if discord_user_id is None and display_name is None:
            raise CampaignConfigError(
                f"{ptbl._where} must specify at least one of discord_user_id or display_name"
            )
        character_name = ptbl.text("character_name")
        assert character_name is not None
        aliases = tuple(ptbl.text_list("aliases", required=False))
        from_session = ptbl.positive_int("from_session", required=False)
        to_session = ptbl.positive_int("to_session", required=False)
        if from_session is not None and to_session is not None and to_session < from_session:
            raise CampaignConfigError(
                f"{ptbl._where}.to_session ({to_session}) cannot be less than "
                f"from_session ({from_session})"
            )
        ptbl.ensure_consumed()
        players.append(
            PlayerMapping(
                character_name=character_name,
                discord_user_id=discord_user_id,
                display_name=display_name,
                aliases=aliases,
                from_session=from_session,
                to_session=to_session,
            )
        )

    session_overrides: dict[str, SessionOverride] = {}
    for sid, stbl in root.subtable_map("session_overrides").items():
        session_overrides[sid] = _parse_session_override(sid, stbl, allow_stopping=False)

    ext_tbl = root.subtable("extraction")
    if ext_tbl is not None:
        ext_model = ext_tbl.text("model", required=False) or DEFAULT_EXTRACTION_MODEL
        raw_effort = ext_tbl.text("reasoning_effort", required=False)
        if raw_effort is not None:
            if raw_effort not in _VALID_REASONING_EFFORTS:
                raise CampaignConfigError(
                    f"{ext_tbl._where}.reasoning_effort {raw_effort!r} is invalid"
                )
            reasoning_effort: str | None = None if raw_effort == "none" else raw_effort
        else:
            reasoning_effort = "low"
        temperature = ext_tbl.optional_float("temperature", min_value=0.0, max_value=2.0)
        max_output_tokens = ext_tbl.positive_int("max_output_tokens", required=False) or 8192
        max_chunk_chars = ext_tbl.positive_int("max_chunk_chars", required=False) or 40_000
        if max_chunk_chars < 4000:
            raise CampaignConfigError(
                f"{ext_tbl._where}.max_chunk_chars must be >= 4000"
            )
        max_chunks = ext_tbl.positive_int("max_chunks_per_session", required=False) or 8
        ext_tbl.ensure_consumed()
        extraction = ExtractionConfig(
            model=ext_model,
            reasoning_effort=reasoning_effort,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            max_chunk_chars=max_chunk_chars,
            max_chunks_per_session=max_chunks,
        )
    else:
        extraction = ExtractionConfig()

    root.ensure_consumed()
    return CampaignConfig(
        schema_version=schema_version,
        campaign_id=campaign_id,
        campaign_name=campaign_name,
        capture_root=capture_root,
        audience=audience,
        allowed_summary_styles=tuple(dict.fromkeys(allowed_styles)),
        exclude_directories=frozenset(exclude_dirs_list),
        players=tuple(players),
        session_overrides=session_overrides,
        extraction=extraction,
    )


def load_overrides(path: Path) -> OverridesConfig:
    """Parse and strictly validate a non-destructive overrides.toml file."""
    root = _load_toml(path)
    schema_version = root.positive_int("schema_version", required=False) or SCHEMA_VERSION
    if schema_version != SCHEMA_VERSION:
        raise CampaignConfigError(
            f"unsupported overrides schema_version {schema_version} (expected {SCHEMA_VERSION})"
        )

    entities: list[EntityOverride] = []
    seen_entity_ids: set[str] = set()
    for etbl in root.table_list("entities"):
        canonical_name = etbl.text("canonical_name")
        assert canonical_name is not None
        kind = etbl.text("kind")
        assert kind is not None
        if kind not in VALID_ENTITY_KINDS:
            raise CampaignConfigError(f"{etbl._where}.kind {kind!r} is invalid")
        entity_id = etbl.text("entity_id", required=False) or f"{kind}-{slugify_id(canonical_name)}"
        if entity_id in seen_entity_ids:
            raise CampaignConfigError(f"duplicate entity_id {entity_id!r} in overrides")
        seen_entity_ids.add(entity_id)
        short_description = etbl.text("short_description", required=False) or ""
        first_session_num = etbl.positive_int("first_session_num", required=False)
        last_session_num = etbl.positive_int("last_session_num", required=False)
        if (
            first_session_num is not None
            and last_session_num is not None
            and last_session_num < first_session_num
        ):
            raise CampaignConfigError(
                f"{etbl._where}.last_session_num cannot be less than first_session_num"
            )

        raw_aliases = etbl.pop_optional("aliases")
        parsed_aliases: list[AliasOverride] = []
        if raw_aliases is not None:
            if not isinstance(raw_aliases, list):
                raise CampaignConfigError(f"{etbl._where}.aliases must be a list")
            for idx, item in enumerate(raw_aliases):
                if isinstance(item, str) and item.strip():
                    parsed_aliases.append(AliasOverride(alias=item.strip(), alias_kind="spelling"))
                elif isinstance(item, dict):
                    atbl = _Table(item, f"{etbl._where}.aliases[{idx}]")
                    alias_text = atbl.text("alias")
                    assert alias_text is not None
                    alias_kind = atbl.text("alias_kind", required=False) or "spelling"
                    if alias_kind not in VALID_ALIAS_KINDS:
                        raise CampaignConfigError(
                            f"{atbl._where}.alias_kind {alias_kind!r} is invalid"
                        )
                    atbl.ensure_consumed()
                    parsed_aliases.append(AliasOverride(alias=alias_text, alias_kind=alias_kind))
                else:
                    raise CampaignConfigError(
                        f"{etbl._where}.aliases[{idx}] must be a string or table"
                    )

        replaces = tuple(etbl.text_list("replaces", required=False))
        etbl.ensure_consumed()
        entities.append(
            EntityOverride(
                entity_id=entity_id,
                kind=kind,
                canonical_name=canonical_name,
                short_description=short_description,
                aliases=tuple(parsed_aliases),
                first_session_num=first_session_num,
                last_session_num=last_session_num,
                replaces=replaces,
            )
        )

    sessions: dict[str, SessionOverride] = {}
    for sid, stbl in root.subtable_map("sessions").items():
        sessions[sid] = _parse_session_override(sid, stbl, allow_stopping=True)

    events: dict[str, EventOverride] = {}
    for eid, evtbl in root.subtable_map("events").items():
        status = evtbl.text("status", required=False)
        if status is not None and status not in VALID_EVENT_STATUSES:
            raise CampaignConfigError(f"{evtbl._where}.status {status!r} is invalid")
        category = evtbl.text("category", required=False)
        if category is not None and category not in VALID_EVENT_CATEGORIES:
            raise CampaignConfigError(f"{evtbl._where}.category {category!r} is invalid")
        summary = evtbl.text("summary", required=False)
        review_state = evtbl.text("review_state", required=False)
        if review_state is not None and review_state not in VALID_REVIEW_STATES:
            raise CampaignConfigError(f"{evtbl._where}.review_state {review_state!r} is invalid")
        exclude = evtbl.flag("exclude", default=False)
        add_entities = tuple(evtbl.text_list("add_entities", required=False))
        evtbl.ensure_consumed()
        events[eid] = EventOverride(
            event_id=eid,
            status=status,
            category=category,
            summary=summary,
            review_state=review_state,
            exclude=exclude,
            add_entities=add_entities,
        )

    root.ensure_consumed()
    return OverridesConfig(
        schema_version=schema_version,
        entities=tuple(entities),
        sessions=sessions,
        events=events,
    )


def resolve_character_names(
    players: tuple[PlayerMapping, ...],
    *,
    discord_user_id: str,
    display_name: str,
    session_num: int | None,
) -> tuple[str, ...]:
    """Resolve all active PC character names for a participant in a given session."""
    id_matches = [p for p in players if p.discord_user_id and p.discord_user_id == discord_user_id]
    candidates = id_matches or [
        p
        for p in players
        if p.display_name and p.display_name.casefold() == display_name.casefold()
    ]
    if not candidates:
        return ()
    if session_num is not None:
        in_range = [
            p
            for p in candidates
            if (p.from_session is None or session_num >= p.from_session)
            and (p.to_session is None or session_num <= p.to_session)
        ]
        return tuple(dict.fromkeys(p.character_name for p in in_range))
    unbounded = [p for p in candidates if p.from_session is None and p.to_session is None]
    if unbounded:
        return tuple(dict.fromkeys(p.character_name for p in unbounded))
    if len(candidates) == 1:
        return (candidates[0].character_name,)
    return ()


def resolve_character_name(
    players: tuple[PlayerMapping, ...],
    *,
    discord_user_id: str,
    display_name: str,
    session_num: int | None,
) -> str | None:
    """Resolve the display speaker character label for a participant in a given session."""
    names = resolve_character_names(
        players,
        discord_user_id=discord_user_id,
        display_name=display_name,
        session_num=session_num,
    )
    return " / ".join(names) if names else None
