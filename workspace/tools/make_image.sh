#!/usr/bin/env bash
# Codex makes one picture and it lands in the post folder.
#   bash tools/make_image.sh posts/<slug> cover.png "what the picture should show, size, text on it"
#   add --replace as a 4th argument to overwrite an existing file of that name
# Codex runs in an empty temporary folder OUTSIDE the studio: started inside it, Codex reads the
# studio's rules and files first and can stall (a lesson from the system this one is copied from).
# The picture must come from THIS job: Codex saves it into the job's own folder. No guessing from
# Codex's shared image folder, where another job's picture could be picked up by mistake.
# Uses Codex's built-in image generation on his ChatGPT plan; it counts toward his Codex limits.
# Adding a picture changes the post, so the post must be checked again afterwards.
set -uo pipefail
. "$(dirname "$0")/lib.sh"
post="${1:?usage: bash tools/make_image.sh posts/<slug> name.png \"brief\" [--replace]}"; post="${post%/}"
name="${2:?missing file name, e.g. cover.png}"
brief="${3:?missing brief}"
replace="${4:-}"
[ -d "$post" ] || die "No folder $post"
case "$name" in */*|.*) die "Give a plain file name like cover.png";; esac
case "$name" in *.png|*.jpg|*.jpeg|*.webp) ;; *) die "The name must end in .png, .jpg or .webp";; esac
codex_bin="$(find_codex)" || die "Codex is not installed (run: bash tools/doctor.sh)"

dest="$post/$name"
if [ -e "$dest" ] && [ "$replace" != "--replace" ]; then  # never overwrite silently: keep both
    base="${name%.*}"; ext="${name##*.}"; n=2
    while [ -e "$post/$base-$n.$ext" ]; do n=$((n + 1)); done
    dest="$post/$base-$n.$ext"
fi

work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
gen="${CODEX_HOME:-$HOME/.codex}/generated_images"; mkdir -p "$gen"
prompt="\$imagegen Do NOT read, list or explore any files. Make ONE image with the built-in image generation tool, then copy that image into the current working directory as $name, and reply with one line saying what you made.

Brief:
$brief"
echo "Codex is making $name (this can take a few minutes)..."
run_limited "${STUDIO_IMAGE_TIMEOUT:-900}" "$codex_bin" exec --skip-git-repo-check --sandbox workspace-write \
    -C "$work" --add-dir "$gen" -o "$work/last_message.txt" "$prompt" < /dev/null > "$work/codex.log" 2>&1
rc=$?
if [ "$rc" != 0 ] || [ ! -s "$work/$name" ]; then
    echo "NO IMAGE: Codex did not save a picture from this job (exit $rc). Its last lines:"
    tail -5 "$work/codex.log"
    exit 1
fi
cp "$work/$name" "$dest"
echo "Saved $dest ($(wc -c < "$dest") bytes). Look at it before using it; then check the post again."
