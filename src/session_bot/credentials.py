"""Reads secrets from systemd-style credential files: $CREDENTIALS_DIRECTORY/<name>.

Secret values are never logged or included in error messages.
"""

from __future__ import annotations

import os
from pathlib import Path


class CredentialError(RuntimeError):
    """Raised when a required secret credential cannot be loaded safely."""


def read_credential(name: str) -> str:
    """Read one trimmed secret from `$CREDENTIALS_DIRECTORY/<name>`."""
    directory = os.environ.get("CREDENTIALS_DIRECTORY")
    if not directory:
        raise CredentialError("CREDENTIALS_DIRECTORY is not set")
    try:
        value = (Path(directory) / name).read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise CredentialError(f"cannot read credential {name}: {exc.strerror}") from None
    if not value:
        raise CredentialError(f"credential {name} is empty")
    if not value.isprintable() or " " in value:
        # Reject terminal paste escape markers or spaces without echoing the secret.
        raise CredentialError(
            f"credential {name} contains spaces or control characters; save it again"
        )
    return value
