#!/usr/bin/env bash
# Both independent checks on one post, one after the other (a 4 GB server should not run two at
# once), then the post's state.   bash tools/review.sh posts/<slug>
set -uo pipefail
. "$(dirname "$0")/lib.sh"
post="${1:?usage: bash tools/review.sh posts/<slug>}"
post="${post%/}"
[ -f "$post/post.md" ] || die "No post.md in $post"
bash "$STUDIO_TOOLS/review_codex.sh" "$post"
python3 "$STUDIO_TOOLS/review_gemini.py" "$post"
echo
python3 "$STUDIO_TOOLS/post_status.py" "$post"
