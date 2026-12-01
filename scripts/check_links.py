#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# ///
"""Check relative links in the Markdown files git tracks. Managed by project-template.

A link passes when its target is tracked by git, spelled with the exact case (macOS
and Windows ignore case; GitHub and Linux don't). A link into a skipped folder only
has to exist on disk, with the exact case, because that folder may be git-ignored.
Web links (http:, mailto: and the like) and #anchors are not checked; no network.
Absolute paths, file: links and paths that leave the repository fail: they work on
one machine only.

Usage: check_links.py [--skip FOLDER]...   (run from the repository root)
Markdown files under docs/archive/, docs/reviews/ and each --skip folder are not
scanned. Exit 1 when a link is broken.
"""

from __future__ import annotations

import argparse
import os
import posixpath
import re
import subprocess
import sys
import unicodedata
from urllib.parse import unquote

ALWAYS_SKIPPED = ("docs/archive", "docs/reviews")
MARKDOWN_SUFFIXES = (".md", ".markdown")

FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
CODE_SPAN = re.compile(r"(`+)(?!`)(?:(?!\n[ \t]*\n).)*?(?<!`)\1(?!`)", re.DOTALL)
HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
REFERENCE_DEFINITION = re.compile(r"^ {0,3}\[(?!\^)[^\]\n]+\]:[ \t]*(<[^>\n]*>|\S+)", re.MULTILINE)
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def git_tracked_files() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], capture_output=True, check=True).stdout.decode(
        "utf-8"
    )
    return [nfc(p) for p in out.split("\0") if p]


def blank(match: re.Match[str]) -> str:
    """Replace matched text with spaces, keeping newlines so line numbers stay right."""
    return re.sub(r"[^\n]", " ", match.group(0))


def strip_code(text: str) -> str:
    """Blank out fenced code blocks, code spans and HTML comments."""
    lines = text.split("\n")
    fence: str | None = None
    for i, line in enumerate(lines):
        m = FENCE.match(line)
        if fence is None:
            if m:
                fence = m.group(1)
                lines[i] = ""
        else:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence):
                fence = None
            lines[i] = ""
    text = "\n".join(lines)
    text = HTML_COMMENT.sub(blank, text)
    return CODE_SPAN.sub(blank, text)


def inline_destination(text: str, start: int) -> str | None:
    """Read a link destination that starts at text[start], just after '('."""
    i = start
    while i < len(text) and text[i] in " \t":
        i += 1
    if i < len(text) and text[i] == "<":
        end = text.find(">", i)
        return None if end == -1 else text[i + 1 : end]
    depth = 0
    j = i
    while j < len(text):
        c = text[j]
        if c == "\\":
            j += 2
            continue
        if c.isspace():
            break
        if c == "(":
            depth += 1
        elif c == ")":
            if depth == 0:
                break
            depth -= 1
        j += 1
    return text[i:j]


def find_links(text: str) -> list[tuple[int, str]]:
    """(offset, destination) for every inline link, image and reference definition."""
    links: list[tuple[int, str]] = []
    for m in re.finditer(r"\]\(", text):
        if m.start() > 0 and text[m.start() - 1] == "\\":
            continue
        dest = inline_destination(text, m.end())
        if dest:
            links.append((m.start(), dest))
    for m in REFERENCE_DEFINITION.finditer(text):
        links.append((m.start(1), m.group(1).strip("<>")))
    return links


def under(path: str, folders: tuple[str, ...]) -> bool:
    return any(path == f or path.startswith(f + "/") for f in folders)


def exists_exact_case(path: str) -> bool:
    """True if path exists on disk with every component spelled exactly as given."""
    current = "."
    for part in path.split("/"):
        try:
            names = {nfc(n) for n in os.listdir(current)}
        except OSError:
            return False
        if part not in names:
            return False
        current = os.path.join(current, part)
    return True


class Checker:
    def __init__(self, tracked: list[str], skipped: tuple[str, ...]) -> None:
        self.skipped = skipped
        self.tracked = {p for p in tracked if os.path.exists(p)}
        self.tracked_dirs = {"."}
        for p in self.tracked:
            parent = posixpath.dirname(p)
            while parent and parent not in self.tracked_dirs:
                self.tracked_dirs.add(parent)
                parent = posixpath.dirname(parent)
        self.lower = {p.lower(): p for p in self.tracked | self.tracked_dirs}

    def problem(self, source: str, dest: str) -> str | None:
        """Why the link from source to dest is broken, or None if it is fine or not checked."""
        if dest.startswith("#"):
            return None
        if re.match(r"^[A-Za-z]:[\\/]", dest) or dest.startswith(("/", "\\")):
            return "absolute path: works on one machine only; use a relative link"
        if SCHEME.match(dest):
            if dest.lower().startswith("file:"):
                return "file: link works on one machine only; use a relative link"
            return None
        path = nfc(unquote(re.split(r"[#?]", dest, maxsplit=1)[0]))
        if not path:
            return None
        target = posixpath.normpath(posixpath.join(posixpath.dirname(source), path))
        if target == ".." or target.startswith("../"):
            return "points outside the repository"
        if target in self.tracked or target in self.tracked_dirs:
            return None
        if under(target, self.skipped):
            if exists_exact_case(target):
                return None
            return f"not found in skipped folder ({target})"
        other = self.lower.get(target.lower())
        if other is not None:
            return f"wrong case: git tracks it as {other}"
        if os.path.exists(target):
            return f"{target} exists but isn't tracked by git: add it, or skip its folder"
        return f"no such file: {target}"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--skip",
        action="append",
        default=[],
        metavar="FOLDER",
        help="folder of recorded content: its Markdown is not scanned, and links into it "
        "only have to exist",
    )
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    skip_args: list[str] = args.skip
    user_skips = tuple(nfc(s.replace("\\", "/").strip("/")) for s in skip_args)
    checker = Checker(git_tracked_files(), ALWAYS_SKIPPED + user_skips)
    sources = sorted(
        p
        for p in checker.tracked
        if p.lower().endswith(MARKDOWN_SUFFIXES) and not under(p, checker.skipped)
    )

    checked = broken = 0
    for source in sources:
        with open(source, encoding="utf-8", errors="replace") as f:
            original = f.read()
        text = strip_code(original)
        for offset, dest in find_links(text):
            reason = checker.problem(source, dest)
            if reason is None and (dest.startswith("#") or SCHEME.match(dest)):
                continue
            checked += 1
            if reason is not None:
                broken += 1
                line = text.count("\n", 0, offset) + 1
                print(f"{source}:{line}: {dest} -> {reason}")

    print(f"links: {checked} relative links in {len(sources)} Markdown files, {broken} broken")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
