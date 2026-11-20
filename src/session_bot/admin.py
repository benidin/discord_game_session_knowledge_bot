"""Local operator commands (`session-kb-admin`).

Forgetting conversations is operator-only (D9); no Discord command reaches this module.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from session_bot.config import ProfileError, load_profile
from session_bot.state import StateError, StateStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="session-kb-admin")
    parser.add_argument("--profile", type=Path, required=True, help="profile TOML file")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("validate", help="check the profile and exit")
    forget = commands.add_parser("forget", help="delete a stored conversation")
    forget.add_argument("message_id", type=int, help="ID of a question or answer message in it")
    forget.add_argument("--yes", action="store_true", help="delete without asking again")
    audit = commands.add_parser("audit", help="print audit records and reports as JSON lines")
    audit.add_argument("--limit", type=int, default=200, help="newest records to show")
    commands.add_parser(
        "purge-expired", help="delete expired conversations, audit records, and reports"
    )
    args = parser.parse_args(argv)

    try:
        profile = load_profile(args.profile)
    except ProfileError as exc:
        print(f"profile error: {exc}", file=sys.stderr)
        return 2

    if args.command == "validate":
        paid_state = "on" if profile.paid_enabled else "off"
        print(
            f"profile {profile.profile_id} is valid "
            f"(campaign {profile.campaign_id}, paid {paid_state})"
        )
        return 0

    if not profile.state_path.exists():
        print(f"state error: {profile.state_path} does not exist", file=sys.stderr)
        return 2
    try:
        store = StateStore.open(profile.state_path)
    except StateError as exc:
        print(f"state error: {exc}", file=sys.stderr)
        return 2
    try:
        now = datetime.now(UTC)
        if args.command == "audit":
            for record in store.audit_log(now, args.limit):
                print(json.dumps(record, ensure_ascii=False))
            return 0
        if args.command == "purge-expired":
            purged = store.purge_expired_audit(
                now, metadata_retention_days=profile.metadata_retention_days
            )
            print(
                f"deleted {purged.conversations} conversation(s), "
                f"{purged.audit_records} audit record(s), "
                f"{purged.reports} report(s), and "
                f"{purged.invocations} invocation(s)"
            )
            return 0
        found = store.conversation_for_message(args.message_id)
        if found is None:
            print("no stored conversation contains that message")
            return 1
        print(
            f"conversation {found.conversation_id} in channel {found.channel_id}: "
            f"{found.turn_count} turn(s), started {found.created_at}, "
            f"expires {found.expires_at}"
        )
        print(
            "Forgetting deletes every turn and branch of it from local storage. "
            "Messages already posted in Discord are not removed."
        )
        if not args.yes:
            print("Re-run with --yes to delete it.")
            return 1
        store.forget_conversation(found.conversation_id)
        print("deleted")
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
