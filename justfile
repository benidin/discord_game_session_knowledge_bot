# Commands for Discord Game Session Knowledge Bot. Run `just` to list them.
# The template manages this file and `copier update` changes it. Don't edit it:
# platform and project recipes are in project.just, which the project owns.

set windows-shell := ["pwsh", "-NoLogo", "-NoProfile", "-Command"]

# List recipes
default:
    @just --list

# One-time setup after cloning: enable git hooks, check tools, fetch dependencies
setup: setup-platforms
    git config core.hooksPath .githooks
    gitleaks version
    uv --version
    @echo "Setup done. Now run: just check"

# Everything that must pass before a commit. One line per step; a failing step prints its full output
check:
    #!/bin/sh
    mkdir -p scratch
    for step in fmt-check lint links test; do
        log="scratch/check-$step.log"
        if "{{ just_executable() }}" "$step" > "$log" 2>&1; then
            echo "ok    $step"
            if [ "$step" = links ]; then
                grep -E '^links: ' "$log" | sed 's/^/      /'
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
check-verbose: fmt-check lint links test

# Fast checks the pre-commit hook runs
pre-commit: fmt-check lint links

# Markdown links: a relative link in a tracked Markdown file must point to a tracked file, exact case (scripts/check_links.py)
links:
    uv run --no-project --quiet scripts/check_links.py

# Scan the whole git history for secrets (the pre-commit hook only sees staged changes)
secrets:
    gitleaks git --redact --no-banner .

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
