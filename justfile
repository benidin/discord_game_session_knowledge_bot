# Commands for Discord Game Session Knowledge Bot. Run `just` to list them.
# The template manages this file and `copier update` changes it. Don't edit it:
# platform and project recipes are in project.just, which the project owns.

set windows-shell := ["pwsh", "-NoLogo", "-NoProfile", "-Command"]

# List recipes
default:
    @just --list

# One-time setup after cloning: enable git hooks, check tools, fetch dependencies
setup: setup-platforms setup-shell
    git config core.hooksPath .githooks
    gitleaks version
    uv --version
    @echo "Setup done. Now run: just check"

# Everything that must pass before a commit. Runs only the Markdown checks when only Markdown outside tests/ changed; use `just check-all` for the full suite
check:
    #!/bin/sh
    set -eu
    if n=$("{{ just_executable() }}" docs-only worktree 2>/dev/null); then
        echo "docs-only ($n changed); running links only (use 'just check-all' for full suite)"
        "{{ just_executable() }}" check-steps links
        exit 0
    fi
    "{{ just_executable() }}" check-steps fmt-check lint links shell test

# Run every check step, even when only Markdown files changed
check-all: (check-steps "fmt-check" "lint" "links" "shell" "test")

[private]
check-steps +steps:
    #!/bin/sh
    mkdir -p scratch
    for step in {{ steps }}; do
        log="scratch/check-$step.log"
        if "{{ just_executable() }}" "$step" > "$log" 2>&1; then
            echo "ok    $step"
            if [ "$step" = links ]; then
                grep -E '^links: ' "$log" | sed 's/^/      /'
            fi
            if [ "$step" = shell ]; then
                grep -E '^shell: ' "$log" | sed 's/^/      /'
            fi
            if [ "$step" = test ]; then
                grep -E '[0-9]+ passed|Executed [0-9]+ tests?|Test run with [0-9]+ tests?|test result:|Test summary|Passed!' "$log" | grep -v 'Executed 0 tests' | tail -n 6 | sed 's/^/      /'
            fi
        else
            cat "$log"
            echo "FAIL  $step (full output above and in $log)"
            exit 1
        fi
    done

# The same checks with every command's full output
check-verbose: fmt-check lint links shell test

# Fast checks the pre-commit hook runs (runs only the Markdown checks when only Markdown outside tests/ is staged)
pre-commit:
    #!/bin/sh
    set -eu
    if n=$("{{ just_executable() }}" docs-only staged 2>/dev/null); then
        echo "pre-commit: docs-only ($n staged); running links only"
        "{{ just_executable() }}" links
        exit 0
    fi
    "{{ just_executable() }}" fmt-check lint links shell

# Exit 0 (and print the count) when changed files are non-empty and all Markdown outside tests/ and Tests/
[private]
docs-only mode:
    #!/bin/sh
    set -eu
    git rev-parse --verify HEAD >/dev/null 2>&1 || exit 1
    if [ "{{ mode }}" = staged ]; then
        files=$(git -c core.quotePath=false diff --cached --no-renames --name-only | sort -u)
    else
        files=$({
            git -c core.quotePath=false diff --no-renames --name-only HEAD
            git -c core.quotePath=false diff --cached --no-renames --name-only
            git -c core.quotePath=false ls-files --others --exclude-standard
        } | sort -u)
    fi
    [ -n "$files" ] || exit 1
    printf '%s\n' "$files" | {
        count=0
        while IFS= read -r f; do
            [ -n "$f" ] || continue
            case "$f" in
                tests/*|Tests/*|*/tests/*|*/Tests/*) exit 1 ;;
                *.[mM][dD]|*.[mM][aA][rR][kK][dD][oO][wW][nN]) count=$((count + 1)) ;;
                *) exit 1 ;;
            esac
        done
        [ "$count" -gt 0 ] || exit 1
        printf '%s\n' "$count"
    }

# Markdown links: a relative link in a tracked Markdown file must point to a tracked file, exact case (scripts/check_links.py)
links:
    uv run --no-project --quiet scripts/check_links.py

# Shell scripts: shellcheck, warnings fail, over tracked *.sh, *.bash and files with a sh/bash/dash shebang, except .githooks/ (the template lints those). No scripts: passes without shellcheck
shell:
    #!/bin/sh
    set -eu
    files=$("{{ just_executable() }}" shell-files)
    if [ -z "$files" ]; then
        echo "shell: no scripts"
        exit 0
    fi
    if ! command -v shellcheck >/dev/null 2>&1; then
        echo "shell: shellcheck is not installed (brew/winget/scoop/apt install shellcheck)" >&2
        exit 1
    fi
    printf '%s\n' "$files" | tr '\n' '\0' | xargs -0 shellcheck --severity=warning
    echo "shell: $(printf '%s\n' "$files" | wc -l | tr -d ' ') scripts, 0 warnings"

# The scripts `just shell` checks, one per line
[private]
shell-files:
    #!/bin/sh
    git -c core.quotePath=false ls-files | LC_ALL=C awk '
        /^\.githooks\// { next }
        {
            f = $0; first = ""
            if ((getline first < f) < 0) next
            close(f)
            if (f ~ /\.(sh|bash)$/ || first ~ /^#! *(\/usr)?\/bin\/(env +)?(ba|da)?sh([ \t\r]|$)/) print f
        }'

# Check shellcheck is installed when the project has shell scripts
[private]
setup-shell:
    #!/bin/sh
    if [ -n "$("{{ just_executable() }}" shell-files)" ]; then shellcheck --version; fi

# Scan the whole git history for secrets (the pre-commit hook only sees staged changes)
secrets:
    #!/bin/sh
    # Fail on 0 commits scanned: unreadable refs (a path over Windows' 260-character limit) make gitleaks pass while scanning nothing.
    out=$(gitleaks git --redact --no-banner . 2>&1); rc=$?
    printf '%s\n' "$out"
    [ "$rc" -eq 0 ] || exit "$rc"
    if printf '%s\n' "$out" | grep -Eq '(^|[^0-9])0 commits scanned'; then
        echo "secrets: gitleaks scanned 0 commits. Check 'git log --all' for broken refs; on Windows try 'git -c core.longpaths=true'." >&2
        exit 1
    fi

# Secrets in history, then dependency vulnerabilities (needs network)
audit: secrets audit-deps

# Report STATE.md, the AGENTS.md project rules, TODO.md, docs/lessons.md and docs/decisions.md against their size limits (docs/runbooks/size-limits.md). Never fails.
sizes:
    #!/bin/sh
    report() {
        if [ "$2" -gt "$3" ]; then s="OVER by $(( $2 - $3 ))"; else s="ok"; fi
        printf '%-26s %6s / %-6s %s\n' "$1" "$2" "$3" "$s"
    }
    if [ -f STATE.md ]; then report "STATE.md" "$(wc -m < STATE.md | tr -d ' ')" 5000; fi
    if [ -f AGENTS.md ]; then
        report "AGENTS.md project rules" "$(awk 'f { n += length($0) + 1 } /^<!-- template:end -->/ { f = 1 } END { print n + 0 }' AGENTS.md)" 8000
    fi
    if [ -f TODO.md ]; then
        report "TODO.md" "$(wc -m < TODO.md | tr -d ' ')" 12000
        awk -v max=500 '
            function flush() { if (n > max) { over++; printf "  item over %d: %5d  %s\n", max, n, substr(head, 1, 60) }; n = 0 }
            /^- / { flush(); head = $0; n = length($0); initem = 1; next }
            /^#/ { flush(); initem = 0; next }
            initem && NF { n += length($0) + 1 }
            END { flush(); printf "TODO.md items over %d: %d\n", max, over + 0 }' TODO.md
        # An item is marked when "(<type> · plan: none|needed)" or "(<type> · [plan](...))" follows its ID (docs/runbooks/planning.md).
        awk '
            /^- / && match($0, /\*\*T[0-9]+\*\*/) {
                id = substr($0, RSTART + 2, RLENGTH - 4)
                if ($0 !~ /\*\*T[0-9]+\*\* \((feature|fix|design|check|chore) · (plan: (none|needed)|\[plan\]\([^)]+\))\)/) { n++; ids = ids " " id }
            }
            END { printf "TODO.md items unmarked: %d%s\n", n + 0, ids }' TODO.md
    fi
    if [ -f docs/lessons.md ]; then report "docs/lessons.md" "$(wc -m < docs/lessons.md | tr -d ' ')" 5000; fi
    if [ -f docs/decisions.md ]; then report "docs/decisions.md" "$(wc -m < docs/decisions.md | tr -d ' ')" 20000; fi

# Delete files in scratch/ older than 7 days, then empty folders. Nothing worth keeping belongs there.
scratch-clean:
    #!/bin/sh
    [ -d scratch ] || exit 0
    find scratch -type f -mtime +7 -delete
    find scratch -mindepth 1 -type d -empty -delete
    du -sh scratch | awk '{ print "scratch/ is now " $1 }'

# Write a git bundle of all branches to $PROJECT_BACKUP_DIR
backup:
    git bundle create "{{ env_var('PROJECT_BACKUP_DIR') }}/discord-game-session-knowledge-bot.bundle" --all
    git bundle verify "{{ env_var('PROJECT_BACKUP_DIR') }}/discord-game-session-knowledge-bot.bundle"

# setup-platforms, fmt, fmt-check, lint, test, build, audit-deps and the per-platform recipes
import 'project.just'
