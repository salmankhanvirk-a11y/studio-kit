#!/usr/bin/env bash
# Sends files to HIS Telegram (the one private chat paired during setup). Nothing else.
#   bash tools/send.sh ready/<slug>          a promoted post: re-verified right now, then sent
#   bash tools/send.sh posts/<slug>          a draft: sent, clearly labelled DRAFT, NOT CHECKED
#   bash tools/send.sh path/to/file ["caption"]
#   bash tools/send.sh --text "message"
# Every delivery says what it is. A ready/ post is checked again at the moment of sending (its files
# unchanged, its receipts genuine, its checks under 24 hours old); if that fails it still goes, because
# he decides, but labelled NOT CLEARED with the reason. The studio keeps the original; Telegram gets a copy.
set -uo pipefail
. "$(dirname "$0")/lib.sh"
[ $# -ge 1 ] || die "usage: bash tools/send.sh ready/<slug> | posts/<slug> | file [caption] | --text \"message\""
telegram_ready || die "Telegram is not set up yet (run: studio-setup)"

if [ "$1" = "--text" ]; then
    tg_text "${2:?missing message}" && echo "Sent the message to his Telegram." || die "Telegram refused the message."
    exit 0
fi

target="${1%/}"
if [ -f "$target" ]; then
    tg_file "$target" "DRAFT, NOT CHECKED: ${2:-$(basename "$target")}" && echo "Sent $target (labelled DRAFT, NOT CHECKED)" || die "Could not send $target"
    exit 0
fi
[ -d "$target" ] || die "Nothing at $target"

slug="$(basename "$target")"
case "$(cd "$target/.." && pwd -P)" in
    "$STUDIO_ROOT/ready")
        verdict="$(python3 "$STUDIO_TOOLS/post_status.py" --verify-ready "$target")"
        label="${verdict%%:*}"
        [ "$label" = CHECKED ] || [ "$label" = "APPROVED BY OWNER" ] || label="NOT CLEARED (${verdict#*: })"
        ;;
    *) label="DRAFT, NOT CHECKED" ;;
esac

sent=0
failed=()
if [ -f "$target/post.md" ]; then
    text="$(cat "$target/post.md")"
    if [ "${#text}" -lt 3800 ]; then
        tg_text "[$label] $slug
$text" && sent=$((sent + 1)) || failed+=("post.md (as a message)")
    else
        tg_file "$target/post.md" "[$label] $slug: full text" && sent=$((sent + 1)) || failed+=("post.md")
    fi
fi
for f in "$target"/*; do
    case "$(basename "$f")" in post.md|MANIFEST.json|reviews) continue;; esac
    [ -f "$f" ] || continue
    tg_file "$f" "[$label] $slug/$(basename "$f")" && sent=$((sent + 1)) || failed+=("$(basename "$f")")
done
if [ "${#failed[@]}" -gt 0 ] || [ "$sent" = 0 ]; then
    echo "DELIVERY INCOMPLETE: sent $sent item(s) from $target, labelled $label."
    [ "${#failed[@]}" -gt 0 ] && echo "Did NOT arrive: ${failed[*]}"
    [ "$sent" = 0 ] && [ "${#failed[@]}" = 0 ] && echo "There was nothing in $target to send."
    exit 1
fi
echo "Sent all $sent item(s) from $target to his Telegram, labelled: $label"
