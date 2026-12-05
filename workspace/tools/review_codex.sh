#!/usr/bin/env bash
# Codex checks one post package: read-only, live web search, answer forced into review_schema.json.
#   bash tools/review_codex.sh posts/<slug>
# Codex runs in an empty temporary folder so it cannot wander through the studio, and it never
# sees Gemini's answer. The verdict is computed from its evidence by studio_lib.py, not taken
# from Codex's own say-so.
set -uo pipefail
. "$(dirname "$0")/lib.sh"
post="${1:?usage: bash tools/review_codex.sh posts/<slug>}"
post="${post%/}"
[ -f "$post/post.md" ] || die "No post.md in $post"

work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
python3 "$STUDIO_TOOLS/studio_lib.py" pack "$post" "$work" || die "Could not read the package $post"
sha="$(cat "$work/sha")"

if ! codex_bin="$(find_codex)"; then
    python3 "$STUDIO_TOOLS/studio_lib.py" record codex "$post" "$sha" --error "Codex is not installed"
    exit 2
fi

prompt="$(cat "$work/prompt.txt")"

img_args=()
while IFS= read -r img; do [ -n "$img" ] && img_args+=(-i "$img"); done < "$work/images.txt"

echo "Codex is checking $post (version ${sha:0:12}); this takes a few minutes..."
run_limited "${STUDIO_REVIEW_TIMEOUT:-900}" "$codex_bin" exec --skip-git-repo-check --sandbox read-only \
    -C "$work" -c 'web_search="live"' --output-schema "$STUDIO_TOOLS/review_schema.json" --json \
    ${img_args[@]+"${img_args[@]}"} -o "$work/reply.json" "$prompt" < /dev/null > "$work/events.jsonl" 2> "$work/codex.log"
rc=$?
# Codex's own activity log for THIS review: how many live searches it ran, and which exact pages it opened.
# A page that blocks Studio's own reading only counts if Codex's log shows it opened that page.
searches="$(python3 - "$work/events.jsonl" "$work/opened.txt" <<'PY'
import json, sys
n, urls = 0, []
for line in open(sys.argv[1], errors="replace"):
    try:
        e = json.loads(line)
    except ValueError:
        continue
    item = e.get("item") or {}
    if e.get("type") != "item.completed" or item.get("type") != "web_search":
        continue
    action = item.get("action") or {}
    if action.get("type") in ("search", "open_page", "find_in_page"):
        n += 1
    for key in ("url", "uri"):
        if isinstance(action.get(key), str) and action[key].startswith("http"):
            urls.append(action[key])
open(sys.argv[2], "w").write("".join(u + "\n" for u in urls))
print(n)
PY
)"
cat "$work/events.jsonl" >> "$work/codex.log"
python3 "$STUDIO_TOOLS/studio_lib.py" record codex "$post" "$sha" --reply "$work/reply.json" \
    --log "$work/codex.log" --rc "$rc" --model "codex" --searches "${searches:-0}" --opened "$work/opened.txt"
