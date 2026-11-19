"""Open a built campaign SQLite corpus read-only and verify integrity and audience policy."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from session_bot.knowledge.schema import (
    AUDIENCE_PLAYER,
    DISALLOWED_PLAYER_STYLES,
    POLICY_VERSION,
    SCHEMA_VERSION,
)

PROGRESS_STEPS = 1000
CACHE_SIZE_PRAGMA_KB = -4000  # ~4 MiB page cache cap for Raspberry Pi 3B


class CorpusError(RuntimeError):
    """The corpus is missing, tampered, or violates schema/campaign/audience rules."""


class QueryBudgetExceeded(RuntimeError):
    """A corpus query exceeded its execution time budget."""


@dataclass(frozen=True)
class CorpusInfo:
    path: Path
    sha256: str
    campaign_id: str
    campaign_name: str
    audience: str
    allowed_styles: tuple[str, ...]
    schema_version: int
    policy_version: int
    session_count: int
    earliest_session_num: int | None
    latest_session_num: int | None
    built_at_utc: str


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def open_corpus(
    path: Path,
    *,
    expected_sha256: str | None = None,
    expected_campaign_id: str | None = None,
    expected_audience: str = AUDIENCE_PLAYER,
    allowed_styles: Iterable[str] | None = None,
) -> tuple[sqlite3.Connection, CorpusInfo]:
    """Verify manifest/checksum/audience policy and open the SQLite corpus read-only."""
    manifest_path = path.with_name(path.name + ".manifest.json")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        sha = _file_sha256(path)
    except (OSError, ValueError) as exc:
        raise CorpusError(f"cannot read corpus or manifest for {path.name}: {exc}") from None

    if not isinstance(manifest, dict):
        raise CorpusError(f"manifest for {path.name} must be a JSON object")
    if sha != manifest.get("sha256"):
        raise CorpusError(f"{path.name} does not match its manifest SHA-256 checksum")
    if expected_sha256 is not None and sha != expected_sha256:
        raise CorpusError(f"{path.name} does not match the expected SHA-256 checksum")
    if manifest.get("audience") != expected_audience:
        raise CorpusError(
            f"{path.name} manifest audience is {manifest.get('audience')!r}, "
            f"expected {expected_audience!r}"
        )
    if expected_campaign_id is not None and manifest.get("campaign_id") != expected_campaign_id:
        raise CorpusError(
            f"{path.name} is for campaign {manifest.get('campaign_id')!r}, "
            f"expected {expected_campaign_id!r}"
        )
    if manifest.get("schema_version") != SCHEMA_VERSION:
        raise CorpusError(
            f"{path.name} manifest schema_version is {manifest.get('schema_version')!r}, "
            f"expected {SCHEMA_VERSION}"
        )
    if manifest.get("policy_version") != POLICY_VERSION:
        raise CorpusError(
            f"{path.name} manifest policy_version is {manifest.get('policy_version')!r}, "
            f"expected {POLICY_VERSION}"
        )

    uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
    con = sqlite3.connect(uri, uri=True, check_same_thread=False)
    con.row_factory = sqlite3.Row
    try:
        con.execute(f"PRAGMA cache_size = {CACHE_SIZE_PRAGMA_KB}")
        meta = {
            str(row[0]): str(row[1])
            for row in con.execute("SELECT key, value FROM corpus_meta")
        }

        if meta.get("schema_version") != str(SCHEMA_VERSION):
            raise CorpusError(
                f"{path.name} has schema_version {meta.get('schema_version')!r}, "
                f"expected {SCHEMA_VERSION}"
            )
        if meta.get("policy_version") != str(POLICY_VERSION):
            raise CorpusError(
                f"{path.name} has policy_version {meta.get('policy_version')!r}, "
                f"expected {POLICY_VERSION}"
            )
        audience = meta.get("audience")
        if audience != expected_audience:
            raise CorpusError(
                f"{path.name} audience is {audience!r}, expected {expected_audience!r}"
            )
        campaign_id = meta.get("campaign_id", "")
        if campaign_id != manifest.get("campaign_id"):
            raise CorpusError(f"{path.name} campaign_id does not match its manifest")

        try:
            meta_styles_raw = json.loads(meta.get("allowed_styles_json", "[]"))
        except json.JSONDecodeError as exc:
            raise CorpusError(f"{path.name} has invalid allowed_styles_json: {exc}") from None
        if not isinstance(meta_styles_raw, list) or not all(
            isinstance(s, str) for s in meta_styles_raw
        ):
            raise CorpusError(f"{path.name} allowed_styles_json must be a list of strings")
        if manifest.get("allowed_styles") != meta_styles_raw:
            raise CorpusError(f"{path.name} manifest allowed_styles does not match corpus_meta")

        effective_allowed = (
            set(allowed_styles) if allowed_styles is not None else set(meta_styles_raw)
        )
        for style in effective_allowed:
            if style.lower() in DISALLOWED_PLAYER_STYLES:
                raise CorpusError(f"{path.name} allows forbidden style {style!r}")

        present_styles = {
            str(row[0])
            for row in con.execute("SELECT DISTINCT style_id FROM summary_sections").fetchall()
        }
        for style in present_styles:
            if style.lower() in DISALLOWED_PLAYER_STYLES or style not in effective_allowed:
                raise CorpusError(
                    f"{path.name} contains disallowed summary style {style!r}"
                )

        # Verify SQLite FTS5 trigram + porter indexes are functional at open time.
        con.execute(
            "SELECT COUNT(*) FROM entities_fts WHERE entities_fts MATCH '\"abc\"'"
        ).fetchone()
        con.execute(
            "SELECT COUNT(*) FROM passages_fts WHERE passages_fts MATCH '\"abc\"'"
        ).fetchone()

        earliest_raw = meta.get("earliest_session_num", "")
        latest_raw = meta.get("latest_session_num", "")
        info = CorpusInfo(
            path=path,
            sha256=sha,
            campaign_id=campaign_id,
            campaign_name=meta.get("campaign_name", campaign_id),
            audience=audience,
            allowed_styles=tuple(meta_styles_raw),
            schema_version=int(meta["schema_version"]),
            policy_version=int(meta["policy_version"]),
            session_count=int(meta.get("session_count", "0")),
            earliest_session_num=int(earliest_raw) if earliest_raw else None,
            latest_session_num=int(latest_raw) if latest_raw else None,
            built_at_utc=meta.get("built_at_utc", ""),
        )
    except (sqlite3.Error, ValueError) as exc:
        con.close()
        raise CorpusError(f"{path.name} cannot be opened safely: {exc}") from None
    except CorpusError:
        con.close()
        raise
    return con, info


@contextmanager
def time_budget(con: sqlite3.Connection, seconds: float = 2.0) -> Iterator[None]:
    """Interrupt any query on `con` that exceeds `seconds`."""
    deadline = time.monotonic() + seconds
    con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, PROGRESS_STEPS)
    try:
        yield
    except sqlite3.OperationalError as exc:
        if "interrupted" in str(exc).lower():
            raise QueryBudgetExceeded(f"corpus query exceeded {seconds:g}s") from None
        raise
    finally:
        con.set_progress_handler(None, 0)
