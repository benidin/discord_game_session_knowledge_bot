"""Durable request and conversation state: one SQLite file per service.

Invocations deduplicate Discord messages across restarts. Attempts record every paid call
before it is dispatched, so a crash cannot hide spending or cause a replay. Conversations
hold admitted questions and posted answers under the accepted retention policy (D9, D13).
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from session_bot.retention import conversation_expiry

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE invocations (
    id INTEGER PRIMARY KEY,
    bot_user_id INTEGER NOT NULL,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    author_id INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('accepted', 'running', 'completed', 'failed', 'rejected', 'expired', 'interrupted')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (bot_user_id, guild_id, channel_id, message_id)
);
CREATE TABLE attempts (
    id INTEGER PRIMARY KEY,
    invocation_id INTEGER NOT NULL REFERENCES invocations (id),
    kind TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('dispatched', 'completed', 'failed', 'unknown')),
    input_tokens INTEGER,
    output_tokens INTEGER,
    cost_usd REAL,
    provider_request_id TEXT,
    dispatched_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE INDEX attempts_by_invocation ON attempts (invocation_id);
CREATE TABLE conversations (
    id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE turns (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations (id) ON DELETE CASCADE,
    parent_turn_id INTEGER REFERENCES turns (id) ON DELETE CASCADE,
    question_message_id INTEGER NOT NULL,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    created_at TEXT NOT NULL,
    evidence_ids TEXT NOT NULL DEFAULT '[]',
    corpus_sha256 TEXT NOT NULL DEFAULT '',
    policy_version INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX turns_by_question ON turns (question_message_id);
CREATE TABLE output_messages (
    message_id INTEGER PRIMARY KEY,
    turn_id INTEGER NOT NULL REFERENCES turns (id) ON DELETE CASCADE,
    part_index INTEGER NOT NULL
);
CREATE TABLE audit_records (
    id INTEGER PRIMARY KEY,
    invocation_id INTEGER,
    conversation_id INTEGER,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    author_id INTEGER NOT NULL,
    question TEXT NOT NULL,
    outcome TEXT NOT NULL,
    reason TEXT NOT NULL,
    posted_text TEXT,
    model_replies TEXT NOT NULL,
    evidence TEXT NOT NULL,
    lookups TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE INDEX audit_by_message ON audit_records (message_id);
CREATE INDEX audit_by_conversation ON audit_records (conversation_id);
CREATE TABLE reports (
    id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    reporter_id INTEGER NOT NULL,
    answer_message_id INTEGER NOT NULL,
    turn_id INTEGER,
    conversation_id INTEGER,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
"""

MAX_BRANCH_DEPTH = 500


@dataclass(frozen=True)
class AuditEntry:
    guild_id: int
    channel_id: int
    message_id: int
    author_id: int
    question: str
    outcome: str
    reason: str
    posted_text: str | None = None
    model_replies: tuple[str, ...] = ()
    evidence: tuple[dict[str, object], ...] = ()
    lookups: tuple[dict[str, object], ...] = ()
    invocation_id: int | None = None
    conversation_id: int | None = None


class StateError(RuntimeError):
    """State is missing, corrupt, or from an unknown schema. Paid work must not run."""


@dataclass(frozen=True)
class InvocationKey:
    bot_user_id: int
    guild_id: int
    channel_id: int
    message_id: int


@dataclass(frozen=True)
class TurnRef:
    turn_id: int
    conversation_id: int


@dataclass(frozen=True)
class PriorTurn:
    question: str
    answer: str
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class ConversationSummary:
    conversation_id: int
    guild_id: int
    channel_id: int
    turn_count: int
    created_at: str
    expires_at: str


@dataclass(frozen=True)
class PurgeResult:
    conversations: int
    audit_records: int
    reports: int
    invocations: int


def _ts(when: datetime) -> str:
    """Fixed-width UTC timestamp so stored values compare correctly as text."""
    if when.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return when.astimezone(UTC).isoformat(timespec="microseconds")


class StateStore:
    """Synchronous SQLite backing store for invocations, attempts, conversations, and audit."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    @classmethod
    def open(cls, path: Path) -> StateStore:
        """Open (or initialize) the state SQLite database, failing closed on corruption."""
        existed = path.exists()
        if not existed:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise StateError(f"cannot create state directory for {path}: {exc}") from None
        try:
            conn = sqlite3.connect(path, isolation_level=None)
        except sqlite3.Error as exc:
            raise StateError(f"cannot open state database {path}: {exc}") from None
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            if existed:
                cls._verify(conn, path)
            else:
                conn.execute("BEGIN")
                for statement in _SCHEMA.split(";"):
                    if statement.strip():
                        conn.execute(statement)
                conn.execute(
                    "INSERT INTO meta (key, value) VALUES ('schema_version', ?)",
                    (str(SCHEMA_VERSION),),
                )
                conn.execute("COMMIT")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = FULL")
            conn.execute("PRAGMA cache_size = -4000")
        except sqlite3.DatabaseError as exc:
            conn.close()
            raise StateError(f"state database {path} is unusable: {exc}") from None
        except StateError:
            conn.close()
            raise
        return cls(conn)

    @staticmethod
    def _verify(conn: sqlite3.Connection, path: Path) -> None:
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise StateError(f"state database {path} failed its integrity check")
        try:
            row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        except sqlite3.OperationalError:
            row = None
        version = int(row[0]) if row is not None and str(row[0]).isdigit() else None
        if version != SCHEMA_VERSION:
            raise StateError(f"state database {path} has an unknown schema")

    def close(self) -> None:
        self._conn.close()

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        # Autocommit mode requires explicit BEGIN IMMEDIATE for write transactions.
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    # Invocations and attempts

    def claim_invocation(self, key: InvocationKey, author_id: int, now: datetime) -> int | None:
        """Record a new invocation. Returns None if this message was already claimed."""
        try:
            cur = self._conn.execute(
                "INSERT INTO invocations (bot_user_id, guild_id, channel_id, message_id,"
                " author_id, status, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, 'accepted', ?, ?)",
                (
                    key.bot_user_id,
                    key.guild_id,
                    key.channel_id,
                    key.message_id,
                    author_id,
                    _ts(now),
                    _ts(now),
                ),
            )
        except sqlite3.IntegrityError:
            return None
        assert cur.lastrowid is not None
        return cur.lastrowid

    def set_invocation_status(self, invocation_id: int, status: str, now: datetime) -> None:
        self._conn.execute(
            "UPDATE invocations SET status = ?, updated_at = ? WHERE id = ?",
            (status, _ts(now), invocation_id),
        )

    def invocation_status(self, invocation_id: int) -> str | None:
        row = self._conn.execute(
            "SELECT status FROM invocations WHERE id = ?", (invocation_id,)
        ).fetchone()
        return None if row is None else str(row[0])

    def begin_attempt(
        self, invocation_id: int, kind: str, max_calls: int, now: datetime
    ) -> int | None:
        """Record a paid call before dispatch. Returns None if the call limit is reached."""
        with self._transaction():
            (count,) = self._conn.execute(
                "SELECT COUNT(*) FROM attempts WHERE invocation_id = ?", (invocation_id,)
            ).fetchone()
            if count >= max_calls:
                return None
            cur = self._conn.execute(
                "INSERT INTO attempts (invocation_id, kind, status, dispatched_at)"
                " VALUES (?, ?, 'dispatched', ?)",
                (invocation_id, kind, _ts(now)),
            )
        assert cur.lastrowid is not None
        return cur.lastrowid

    def finish_attempt(
        self,
        attempt_id: int,
        status: str,
        now: datetime,
        *,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        cost_usd: float | None = None,
        provider_request_id: str | None = None,
    ) -> None:
        self._conn.execute(
            "UPDATE attempts SET status = ?, finished_at = ?, input_tokens = ?,"
            " output_tokens = ?, cost_usd = ?, provider_request_id = ? WHERE id = ?",
            (
                status,
                _ts(now),
                input_tokens,
                output_tokens,
                cost_usd,
                provider_request_id,
                attempt_id,
            ),
        )

    def attempts_for(self, invocation_id: int) -> list[tuple[str, str]]:
        """Return `(kind, status)` for each attempt, oldest first."""
        rows = self._conn.execute(
            "SELECT kind, status FROM attempts WHERE invocation_id = ? ORDER BY id",
            (invocation_id,),
        ).fetchall()
        return [(str(k), str(s)) for k, s in rows]

    def recover_after_restart(self, now: datetime) -> tuple[int, int]:
        """Mark work cut off by a stop or crash without replaying paid calls.

        Returns `(interrupted_invocations, unknown_billing_attempts)`.
        """
        with self._transaction():
            interrupted = self._conn.execute(
                "UPDATE invocations SET status = 'interrupted', updated_at = ?"
                " WHERE status IN ('accepted', 'running')",
                (_ts(now),),
            ).rowcount
            unknown = self._conn.execute(
                "UPDATE attempts SET status = 'unknown', finished_at = ?"
                " WHERE status = 'dispatched'",
                (_ts(now),),
            ).rowcount
        return interrupted, unknown

    # Conversations

    def save_turn(
        self,
        *,
        guild_id: int,
        channel_id: int,
        question_message_id: int,
        question: str,
        answer: str,
        parent: TurnRef | None,
        now: datetime,
        evidence_ids: tuple[str, ...] = (),
        corpus_sha256: str = "",
        policy_version: int = 0,
    ) -> TurnRef:
        """Persist an answered turn before sending. A turn with no parent starts a conversation."""
        with self._transaction():
            if parent is None:
                cur = self._conn.execute(
                    "INSERT INTO conversations (guild_id, channel_id, created_at, expires_at)"
                    " VALUES (?, ?, ?, ?)",
                    (guild_id, channel_id, _ts(now), _ts(conversation_expiry(now))),
                )
                assert cur.lastrowid is not None
                conversation_id = cur.lastrowid
            else:
                conversation_id = parent.conversation_id
            cur = self._conn.execute(
                "INSERT INTO turns (conversation_id, parent_turn_id, question_message_id,"
                " question, answer, created_at, evidence_ids, corpus_sha256, policy_version)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    conversation_id,
                    None if parent is None else parent.turn_id,
                    question_message_id,
                    question,
                    answer,
                    _ts(now),
                    json.dumps(evidence_ids),
                    corpus_sha256,
                    policy_version,
                ),
            )
            assert cur.lastrowid is not None
            return TurnRef(cur.lastrowid, conversation_id)

    def record_posted(
        self, turn: TurnRef, output_message_ids: list[int], now: datetime, *, renew: bool = True
    ) -> None:
        """Map posted Discord messages to `turn`. A complete answer renews expiry."""
        with self._transaction():
            self._conn.executemany(
                "INSERT INTO output_messages (message_id, turn_id, part_index) VALUES (?, ?, ?)",
                [(mid, turn.turn_id, i) for i, mid in enumerate(output_message_ids)],
            )
            if renew:
                expiry = _ts(conversation_expiry(now))
                self._conn.execute(
                    "UPDATE conversations SET expires_at = MAX(expires_at, ?) WHERE id = ?",
                    (expiry, turn.conversation_id),
                )
                self._conn.execute(
                    "UPDATE audit_records SET expires_at = MAX(expires_at, ?)"
                    " WHERE conversation_id = ?",
                    (expiry, turn.conversation_id),
                )
                self._conn.execute(
                    "UPDATE reports SET expires_at = MAX(expires_at, ?)"
                    " WHERE conversation_id = ?",
                    (expiry, turn.conversation_id),
                )

    def find_answer_turn(
        self, guild_id: int, channel_id: int, message_id: int, now: datetime
    ) -> TurnRef | None:
        """Return the turn `message_id` belongs to, if in this guild/channel and unexpired."""
        row = self._conn.execute(
            "SELECT t.id, t.conversation_id FROM output_messages o"
            " JOIN turns t ON t.id = o.turn_id"
            " JOIN conversations c ON c.id = t.conversation_id"
            " WHERE o.message_id = ? AND c.guild_id = ? AND c.channel_id = ?"
            " AND c.expires_at > ?",
            (message_id, guild_id, channel_id, _ts(now)),
        ).fetchone()
        return None if row is None else TurnRef(int(row[0]), int(row[1]))

    def branch(self, turn: TurnRef, max_recent: int) -> list[PriorTurn]:
        """Return the root plus up to `max_recent` recent turns ending at `turn`, oldest first."""
        rows = self._conn.execute(
            "WITH RECURSIVE chain(id, parent, depth) AS ("
            " SELECT id, parent_turn_id, 0 FROM turns WHERE id = ? AND conversation_id = ?"
            " UNION ALL SELECT t.id, t.parent_turn_id, c.depth + 1 FROM turns t"
            " JOIN chain c ON t.id = c.parent WHERE c.depth < ?)"
            " SELECT t.question, t.answer, t.evidence_ids, c.depth FROM chain c"
            " JOIN turns t ON t.id = c.id ORDER BY c.depth DESC",
            (turn.turn_id, turn.conversation_id, MAX_BRANCH_DEPTH),
        ).fetchall()
        chosen = rows[-max_recent:] if max_recent > 0 else []
        if rows and rows[0] not in chosen:
            chosen = [rows[0], *chosen]
        return [PriorTurn(str(q), str(a), tuple(json.loads(e))) for q, a, e, _ in chosen]

    def conversation_for_message(self, message_id: int) -> ConversationSummary | None:
        """Operator lookup by a question or answer message ID. Ignores expiry."""
        row = self._conn.execute(
            "SELECT c.id, c.guild_id, c.channel_id, c.created_at, c.expires_at,"
            " (SELECT COUNT(*) FROM turns WHERE conversation_id = c.id)"
            " FROM conversations c WHERE c.id IN ("
            "   SELECT t.conversation_id FROM turns t WHERE t.question_message_id = ?"
            "   UNION"
            "   SELECT t.conversation_id FROM output_messages o JOIN turns t ON t.id = o.turn_id"
            "   WHERE o.message_id = ?)",
            (message_id, message_id),
        ).fetchone()
        if row is None:
            return None
        return ConversationSummary(
            conversation_id=int(row[0]),
            guild_id=int(row[1]),
            channel_id=int(row[2]),
            created_at=str(row[3]),
            expires_at=str(row[4]),
            turn_count=int(row[5]),
        )

    def forget_conversation(self, conversation_id: int) -> bool:
        """Delete a conversation, its branches, message mappings, audits, and reports."""
        with self._transaction():
            self._conn.execute(
                "DELETE FROM audit_records WHERE conversation_id = ? OR message_id IN"
                " (SELECT question_message_id FROM turns WHERE conversation_id = ?)",
                (conversation_id, conversation_id),
            )
            self._conn.execute("DELETE FROM reports WHERE conversation_id = ?", (conversation_id,))
            cur = self._conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
        return cur.rowcount > 0

    # Audit mode (D13)

    def _linked_expiry(self, conversation_id: int | None, now: datetime) -> str:
        expiry = _ts(conversation_expiry(now))
        if conversation_id is None:
            return expiry
        row = self._conn.execute(
            "SELECT expires_at FROM conversations WHERE id = ?",
            (conversation_id,),
        ).fetchone()
        return expiry if row is None else max(str(row[0]), expiry)

    def record_audit(self, entry: AuditEntry, now: datetime) -> None:
        with self._transaction():
            expires_at = self._linked_expiry(entry.conversation_id, now)
            self._conn.execute(
                "INSERT INTO audit_records (invocation_id, conversation_id, guild_id, channel_id,"
                " message_id, author_id, question, outcome, reason, posted_text, model_replies,"
                " evidence, lookups, created_at, expires_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    entry.invocation_id,
                    entry.conversation_id,
                    entry.guild_id,
                    entry.channel_id,
                    entry.message_id,
                    entry.author_id,
                    entry.question,
                    entry.outcome,
                    entry.reason,
                    entry.posted_text,
                    json.dumps(entry.model_replies),
                    json.dumps(entry.evidence),
                    json.dumps(entry.lookups),
                    _ts(now),
                    expires_at,
                ),
            )

    def add_report(
        self,
        *,
        guild_id: int,
        channel_id: int,
        reporter_id: int,
        answer_message_id: int,
        turn: TurnRef | None,
        reason: str,
        now: datetime,
    ) -> None:
        conversation_id = None if turn is None else turn.conversation_id
        with self._transaction():
            expires_at = self._linked_expiry(conversation_id, now)
            self._conn.execute(
                "INSERT INTO reports (guild_id, channel_id, reporter_id, answer_message_id,"
                " turn_id, conversation_id, reason, created_at, expires_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    guild_id,
                    channel_id,
                    reporter_id,
                    answer_message_id,
                    None if turn is None else turn.turn_id,
                    conversation_id,
                    reason,
                    _ts(now),
                    expires_at,
                ),
            )

    def audit_log(self, now: datetime, limit: int) -> list[dict[str, object]]:
        """Return unexpired audit records and reports, newest first."""
        self._conn.row_factory = sqlite3.Row
        try:
            records = [
                dict(r) | {"type": "question"}
                for r in self._conn.execute(
                    "SELECT * FROM audit_records WHERE expires_at > ? ORDER BY id DESC LIMIT ?",
                    (_ts(now), limit),
                )
            ]
            reports = [
                dict(r) | {"type": "report"}
                for r in self._conn.execute(
                    "SELECT r.*, t.question, t.answer FROM reports r"
                    " LEFT JOIN turns t ON t.id = r.turn_id"
                    " WHERE r.expires_at > ? ORDER BY r.id DESC LIMIT ?",
                    (_ts(now), limit),
                )
            ]
        finally:
            self._conn.row_factory = None
        for record in records:
            for key in ("model_replies", "evidence", "lookups"):
                record[key] = json.loads(str(record[key]))
        return reports + records

    def purge_expired_audit(
        self, now: datetime, metadata_retention_days: int | None = None
    ) -> PurgeResult:
        cutoff = _ts(now)
        with self._transaction():
            conversations = self._conn.execute(
                "DELETE FROM conversations WHERE expires_at <= ?",
                (cutoff,),
            ).rowcount
            records = self._conn.execute(
                "DELETE FROM audit_records WHERE expires_at <= ?",
                (cutoff,),
            ).rowcount
            reports = self._conn.execute(
                "DELETE FROM reports WHERE expires_at <= ?",
                (cutoff,),
            ).rowcount
            invocations = 0
            if metadata_retention_days is not None:
                meta_cutoff = _ts(now - timedelta(days=metadata_retention_days))
                self._conn.execute(
                    "DELETE FROM attempts WHERE invocation_id IN ("
                    " SELECT id FROM invocations"
                    " WHERE updated_at <= ? AND status NOT IN ('accepted', 'running')"
                    ")",
                    (meta_cutoff,),
                )
                invocations = self._conn.execute(
                    "DELETE FROM invocations"
                    " WHERE updated_at <= ? AND status NOT IN ('accepted', 'running')",
                    (meta_cutoff,),
                ).rowcount
        return PurgeResult(
            conversations=conversations,
            audit_records=records,
            reports=reports,
            invocations=invocations,
        )


class StateRunner:
    """Runs every StateStore call on one dedicated worker thread."""

    def __init__(self, executor: ThreadPoolExecutor, store: StateStore) -> None:
        self._executor = executor
        self._store = store

    @classmethod
    async def open(cls, path: Path) -> StateRunner:
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="state")
        loop = asyncio.get_running_loop()
        try:
            store = await loop.run_in_executor(executor, StateStore.open, path)
        except BaseException:
            executor.shutdown(wait=False)
            raise
        return cls(executor, store)

    async def call[T](self, fn: Callable[[StateStore], T]) -> T:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._executor, fn, self._store)

    async def close(self) -> None:
        await self.call(StateStore.close)
        self._executor.shutdown(wait=True)
