#!/usr/bin/env bash
# Health check in plain words. Changes nothing.
#   bash tools/doctor.sh            print the report
#   bash tools/doctor.sh --notify   also send it to his Telegram if anything is wrong
set -uo pipefail
. "$(dirname "$0")/lib.sh"
problems=0
lines=()
say() { lines+=("$1"); echo "$1"; }
bad() { say "✖ $1"; problems=$((problems + 1)); }

if command -v claude >/dev/null 2>&1 && claude auth status >/dev/null 2>&1; then
    say "✔ Claude: signed in"
else
    bad "Claude: not signed in. Fix: connect with Termius and type: sudo studio-setup"
fi

if codex_bin="$(find_codex)" && "$codex_bin" login status >/dev/null 2>&1; then
    say "✔ Codex: signed in with ChatGPT"
else
    bad "Codex: not signed in. Fix: sudo studio-setup"
fi

model="${GEMINI_MODEL:-gemini-3.8-flash}"
if [ -z "${GEMINI_API_KEY:-}" ]; then
    bad "Gemini: no API key. Fix: sudo studio-setup"
else
    code="$(curl -s -o /dev/null -w '%{http_code}' -m 20 -H "x-goog-api-key: ${GEMINI_API_KEY}" \
        "https://generativelanguage.googleapis.com/v1beta/models/${model}")"
    if [ "$code" = 200 ]; then say "✔ Gemini: key works ($model)"; else bad "Gemini: the key was refused (HTTP $code). Fix: sudo studio-setup"; fi
fi

if telegram_ready && curl -fsS -m 20 "${TG_API}/bot${TELEGRAM_TOKEN}/getMe" >/dev/null 2>&1; then
    say "✔ Telegram: connected"
else
    bad "Telegram: not connected. Fix: sudo studio-setup"
fi

if command -v systemctl >/dev/null 2>&1; then
    if systemctl is-active --quiet studio; then
        # running is not the same as working: look for a stuck question or a sign-in failure in its log
        inv="$(systemctl show -p InvocationID --value studio 2>/dev/null)"   # this run only, not old runs
        stuck="$(journalctl -u studio _SYSTEMD_INVOCATION_ID="$inv" -n 60 --no-pager 2>/dev/null | grep -iE '\(y/n\)|\[y/N\]|trust .*\?|not logged in|log ?in required|could not reach' | tail -1)"
        if [ -n "$stuck" ]; then
            bad "Studio is running but stuck: ${stuck##*]: }. Fix: studio-setup"
        elif ! journalctl -u studio -n 1 --no-pager >/dev/null 2>&1; then
            say "✔ Studio is running (its log could not be read, so a stuck question would not show here)"
        else
            say "✔ Studio is running (it shows as \"Studio\" in the Claude app, Code tab)"
        fi
    else
        bad "Studio is not running. Fix: sudo systemctl restart studio, or sudo studio-setup"
    fi
fi

free_mb="$(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo 2>/dev/null || echo "")"
[ -n "$free_mb" ] && { [ "$free_mb" -lt 400 ] && bad "Memory nearly full (${free_mb} MB free)" || say "✔ Memory: ${free_mb} MB free"; }
disk_pct="$(df -P "$STUDIO_ROOT" | awk 'NR==2{gsub("%","",$5); print $5}')"
[ -n "$disk_pct" ] && { [ "$disk_pct" -gt 90 ] && bad "Disk ${disk_pct}% full" || say "✔ Disk: ${disk_pct}% used"; }

echo
if [ "$problems" = 0 ]; then echo "All good."; else echo "$problems problem(s). Each line above says how to fix it."; fi
if [ "${1:-}" = "--notify" ] && [ "$problems" -gt 0 ] && telegram_ready; then
    tg_text "Studio health check: $problems problem(s)
$(printf '%s\n' "${lines[@]}")" || true
fi
exit $((problems > 0))
