#!/usr/bin/env bash
# A second opinion from Codex on an idea, hook, angle or plan. NOT a fact-check (use review.sh).
#   bash tools/ask_codex.sh "question"
# Read-only: Codex can read the studio for context and search the web, but cannot change anything.
set -uo pipefail
. "$(dirname "$0")/lib.sh"
[ $# -ge 1 ] || die "usage: bash tools/ask_codex.sh \"question\""
codex_bin="$(find_codex)" || die "Codex is not installed (run: bash tools/doctor.sh)"
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
run_limited "${STUDIO_ASK_TIMEOUT:-600}" "$codex_bin" exec --skip-git-repo-check --sandbox read-only \
    -C "$STUDIO_ROOT" -c 'web_search="live"' -o "$work/reply.txt" \
    "Second opinion requested by Claude, who runs this studio. Answer briefly and concretely. Disagree if you disagree.

$*" < /dev/null > "$work/log" 2>&1
rc=$?
if [ -s "$work/reply.txt" ]; then cat "$work/reply.txt"; else echo "Codex gave no answer (exit $rc):"; tail -5 "$work/log"; exit 1; fi
