# Shared shell helpers for the studio tools. Sourced, never run directly.
STUDIO_TOOLS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
STUDIO_ROOT="$(dirname "$STUDIO_TOOLS")"
export PATH="$HOME/.local/bin:$PATH:/usr/local/bin:/usr/bin:/bin"
STUDIO_ENV="${STUDIO_ENV:-$HOME/.studio/studio.env}"
# shellcheck disable=SC1090
[ -r "$STUDIO_ENV" ] && { set -a; . "$STUDIO_ENV"; set +a; }

die() { echo "$*" >&2; exit 1; }

find_codex() {
    command -v codex 2>/dev/null && return 0
    [ -x "$HOME/.local/bin/codex" ] && { echo "$HOME/.local/bin/codex"; return 0; }
    return 1
}

# run_limited SECONDS command...  (GNU timeout on the server; perl alarm elsewhere)
run_limited() {
    local secs="$1"; shift
    if command -v timeout >/dev/null 2>&1; then timeout "$secs" "$@"
    else perl -e 'alarm shift; exec @ARGV or die "exec failed: $!\n"' "$secs" "$@"; fi
}

telegram_ready() { [ -n "${TELEGRAM_TOKEN:-}" ] && [ -n "${TELEGRAM_CHAT_ID:-}" ]; }
TG_API="${STUDIO_TG_API:-https://api.telegram.org}"   # overridable only so the tests can watch what is sent

# tg_text "message"   Sends to HIS chat only (the one chat id paired during setup).
tg_text() {
    telegram_ready || { echo "Telegram is not set up yet (run: sudo studio-setup)" >&2; return 2; }
    curl -fsS -m 30 "${TG_API}/bot${TELEGRAM_TOKEN}/sendMessage" \
        --form-string "chat_id=${TELEGRAM_CHAT_ID}" --form-string "text=$1" \
        --form-string "disable_web_page_preview=true" >/dev/null
}

# tg_file PATH ["caption"]   Sent as a document, so pictures keep full quality.
tg_file() {
    telegram_ready || { echo "Telegram is not set up yet (run: sudo studio-setup)" >&2; return 2; }
    curl -fsS -m 300 "${TG_API}/bot${TELEGRAM_TOKEN}/sendDocument" \
        --form-string "chat_id=${TELEGRAM_CHAT_ID}" -F "document=@$1" \
        --form-string "caption=${2:-}" >/dev/null
}
