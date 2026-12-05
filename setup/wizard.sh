#!/usr/bin/env bash
# The studio setup wizard. Run it with:  studio-setup
#
# RESUMABLE: every step first checks whether its job is already done (and still working), so
# running it again continues where it stopped, and later repairs whatever broke (an expired
# sign-in, a stopped service). Nothing here posts or publishes anything.
#
# Runs as root inside tmux (studio-setup arranges that). Everything the studio itself uses runs as
# the ordinary user "studio", in /home/studio, the same home the always-on service uses.
set -uo pipefail
KIT=/opt/studio-kit
U=studio
H=/home/$U
WS=$H/studio
ENVF=$H/.studio/studio.env
STATE=/var/lib/studio-setup
CI="${STUDIO_CI:-0}"
mkdir -p "$STATE"
DEGRADED=()   # what does not work yet; the final message says so instead of claiming "ready"
degrade() { DEGRADED+=("$1"); }

# ---------- small helpers ----------
title() { printf '\n\033[1m== %s ==\033[0m\n' "$*"; }
ok()    { printf '  \033[32m✔\033[0m %s\n' "$*"; }
warn()  { printf '  \033[31m✖\033[0m %s\n' "$*"; }
say()   { printf '  %s\n' "$*"; }
ask()   { local a; read -r -p "  $1 " a < /dev/tty; printf '%s' "$a"; }
confirm() { case "$(ask "$1 (y/n)")" in y|Y|yes|Yes|YES) return 0;; *) return 1;; esac; }
pause() { read -r -p "  Press Enter when you are ready. " _ < /dev/tty; }
done_mark() { touch "$STATE/$1.done"; }
is_done()   { [ -f "$STATE/$1.done" ]; }
as_user() { sudo -u "$U" -H env HOME="$H" PATH="$H/.local/bin:/usr/local/bin:/usr/bin:/bin" STUDIO_ENV="$ENVF" "$@"; }

env_get() { [ -f "$ENVF" ] && grep -E "^$1=" "$ENVF" | tail -1 | cut -d= -f2- | sed 's/^"//; s/"$//'; }
env_set() {
    install -d -o "$U" -g "$U" -m 700 "$H/.studio"
    touch "$ENVF"
    { grep -v -E "^$1=" "$ENVF" || true; printf '%s="%s"\n' "$1" "$2"; } > "$ENVF.tmp"
    mv "$ENVF.tmp" "$ENVF"; chown "$U:$U" "$ENVF"; chmod 600 "$ENVF"
}

tg() {  # send a Telegram message to his paired chat; silent no-op until Telegram is set up
    local t c; t="$(env_get TELEGRAM_TOKEN)"; c="$(env_get TELEGRAM_CHAT_ID)"
    [ -n "$t" ] && [ -n "$c" ] || return 0
    curl -fsS -m 20 "https://api.telegram.org/bot$t/sendMessage" --form-string "chat_id=$c" \
        --form-string "text=$1" --form-string "disable_web_page_preview=true" >/dev/null 2>&1 || true
}

# While a sign-in runs, watch this screen and send every new link (and any one-time code) to his
# Telegram, so he can TAP it instead of copying a long link out of a phone terminal.
FWD_PID=""
forward_links_start() {
    [ -n "${TMUX_PANE:-}" ] || return 0
    [ -n "$(env_get TELEGRAM_CHAT_ID)" ] || return 0
    tmux clear-history -t "$TMUX_PANE" 2>/dev/null; clear
    (
        seen=" "
        end=$((SECONDS + 1200))
        while [ "$SECONDS" -lt "$end" ]; do
            sleep 2
            buf="$(tmux capture-pane -p -J -S -300 -t "$TMUX_PANE" 2>/dev/null)" || continue
            for u in $(printf '%s\n' "$buf" | grep -oE 'https://[^[:space:]"<>]+'); do
                case "$seen" in *" $u "*) continue;; esac
                seen="$seen$u "
                code="$(printf '%s\n' "$buf" | grep -oE '\b[A-Z0-9]{4}-[A-Z0-9]{4,5}\b' | tail -1)"
                tg "$1: tap this link to sign in.${code:+ Your one-time code is $code}
$u"
            done
        done
    ) &
    FWD_PID=$!
}
forward_links_stop() { [ -n "$FWD_PID" ] && kill "$FWD_PID" 2>/dev/null; FWD_PID=""; }
trap forward_links_stop EXIT

# ---------- the steps ----------
step_system() {
    if ! id "$U" >/dev/null 2>&1; then
        useradd -m -s /bin/bash "$U" || return 1
    fi
    usermod -aG systemd-journal "$U" 2>/dev/null || true   # so its health check can read Studio's log
    ok "User '$U' exists (the studio runs as this user, not as root)"
}

step_tools() {
    if [ ! -x "$H/.local/bin/claude" ]; then
        say "Installing Claude Code..."
        as_user bash -c 'curl -fsSL https://claude.ai/install.sh | bash' > "$STATE/claude-install.log" 2>&1 \
            || { warn "Claude Code did not install. The end of the log:"; tail -5 "$STATE/claude-install.log"; return 1; }
    fi
    ok "Claude Code $(as_user "$H/.local/bin/claude" --version 2>/dev/null | head -1)"
    if [ ! -x "$H/.local/bin/codex" ]; then
        say "Installing Codex..."
        as_user env CODEX_NON_INTERACTIVE=true sh -c 'curl -fsSL https://chatgpt.com/codex/install.sh | sh' > "$STATE/codex-install.log" 2>&1 \
            || { warn "Codex did not install. The end of the log:"; tail -5 "$STATE/codex-install.log"; return 1; }
    fi
    [ -x "$H/.local/bin/codex" ] || { warn "Codex installed, but not where expected ($H/.local/bin/codex)"; return 1; }
    ok "$(as_user "$H/.local/bin/codex" --version 2>/dev/null | head -1)"
}

step_workspace() {
    if [ ! -d "$WS" ]; then
        cp -a "$KIT/workspace" "$WS"
    else
        cp -an "$KIT/workspace/." "$WS/"     # add anything missing; never overwrite his files
    fi
    mkdir -p "$WS/posts" "$WS/ready" "$WS/logs"
    chown -R "$U:$U" "$WS"
    chmod +x "$WS"/tools/*.sh "$WS"/tools/*.py 2>/dev/null
    # Claude Code settings for this user: the checklist panel on, no browser-opening on a server.
    install -d -o "$U" -g "$U" "$H/.claude"
    as_user python3 - "$H/.claude/settings.json" <<'PY'
import json, os, sys
p = sys.argv[1]
try:
    s = json.load(open(p))
except Exception:
    s = {}
env = s.setdefault("env", {})
env.setdefault("CLAUDE_CODE_ENABLE_TODO_TOOLS", "1")
env.setdefault("CLAUDE_CODE_ARTIFACT_AUTO_OPEN", "0")
json.dump(s, open(p, "w"), indent=2)
PY
    if [ ! -d "$WS/.git" ]; then   # a history of every change to his studio, kept on the server
        as_user git -C "$WS" init -q
        as_user git -C "$WS" config user.name "Studio"
        as_user git -C "$WS" config user.email "studio@localhost"
        printf 'logs/\nposts/_selftest-*/\n' > "$WS/.gitignore"; chown "$U:$U" "$WS/.gitignore"
        as_user git -C "$WS" add -A && as_user git -C "$WS" commit -qm "Studio set up" || true
    fi
    ok "Studio folder ready: $WS"
}

step_telegram() {
    local t c name chat
    t="$(env_get TELEGRAM_TOKEN)"; c="$(env_get TELEGRAM_CHAT_ID)"
    if [ -n "$t" ] && [ -n "$c" ] && curl -fsS -m 20 "https://api.telegram.org/bot$t/getMe" >/dev/null 2>&1; then
        ok "Telegram connected"; return 0
    fi
    say "Studio sends you files and sign-in links on Telegram, through a private bot only you use."
    say "1. Open Telegram and search for  @BotFather  (it has a blue tick)."
    say "2. Send it:  /newbot   Give it any name, then a username that ends in 'bot'."
    say "3. BotFather replies with a TOKEN (looks like 123456789:AAH...). Tap the token to copy it."
    while :; do
        t="$(ask "4. Paste the token here and press Enter:")"
        t="$(printf '%s' "$t" | tr -d '[:space:]')"
        if [[ "$t" =~ ^[0-9]{5,}:[A-Za-z0-9_-]{30,}$ ]] && name="$(curl -fsS -m 20 "https://api.telegram.org/bot$t/getMe" | jq -r '.result.username')" && [ -n "$name" ] && [ "$name" != null ]; then
            break
        fi
        warn "Telegram did not accept that token. Copy it again from BotFather (the whole thing)."
    done
    env_set TELEGRAM_TOKEN "$t"
    say "Now open your bot: https://t.me/$name  and send it any message, for example: hi"
    say "Waiting for your message (up to 5 minutes)..."
    chat=""
    for _ in $(seq 1 100); do
        chat="$(curl -fsS -m 20 "https://api.telegram.org/bot$t/getUpdates" \
            | jq -r '[.result[] | (.message // .edited_message) | select(.chat.type == "private") | .chat.id] | last // empty')"
        [ -n "$chat" ] && break
        sleep 3
    done
    [ -n "$chat" ] || { warn "No message arrived. Run studio-setup again and send the bot a message."; return 1; }
    env_set TELEGRAM_CHAT_ID "$chat"
    tg "Studio is connected. Sign-in links, pictures and posts will arrive here. Only this chat receives them."
    if confirm "Did a message just arrive from your bot?"; then ok "Telegram connected (@$name)"; else
        env_set TELEGRAM_CHAT_ID ""; warn "Let's try again: run studio-setup."; return 1; fi
}

step_claude_login() {
    if as_user "$H/.local/bin/claude" auth status >/dev/null 2>&1; then ok "Claude: signed in"; return 0; fi
    say "Sign in to CLAUDE (the account with your Pro plan)."
    say "A link will appear below AND arrive on Telegram: tap it there, sign in, approve."
    say "If the page then shows a code, copy it, come back here and paste it where it says"
    say "'Paste code here', then press Enter. If you are asked how to sign in, choose your Claude"
    say "account (subscription), not an API key."
    pause
    forward_links_start "Claude"
    as_user "$H/.local/bin/claude" auth login
    forward_links_stop
    if as_user "$H/.local/bin/claude" auth status >/dev/null 2>&1; then ok "Claude: signed in"; else
        warn "Claude is not signed in yet. Run studio-setup to try again."; return 1; fi
}

step_codex_login() {
    if as_user "$H/.local/bin/codex" login status >/dev/null 2>&1; then ok "Codex: signed in"; return 0; fi
    say "Sign in to CODEX with your ChatGPT account (Plus plan)."
    say "First, one setting: in ChatGPT (the app or chatgpt.com) open Settings, then Security, and"
    say "turn ON signing in with a device code (Codex calls it device code login). Then come back."
    pause
    say "A short link and a one-time code will appear below and on Telegram. Open the link, sign in,"
    say "type the code. The code expires in 15 minutes."
    forward_links_start "Codex"
    as_user "$H/.local/bin/codex" login --device-auth
    forward_links_stop
    if as_user "$H/.local/bin/codex" login status >/dev/null 2>&1; then ok "Codex: signed in"; else
        warn "Codex is not signed in yet. If it said device code login is not enabled, turn that setting on and run studio-setup again."
        return 1; fi
}

gemini_probe() {  # $1 key, $2 model -> prints "OK <sources>" or the error; grounded, like a real check
    local out code
    out="$(mktemp)"
    code="$(curl -s -o "$out" -w '%{http_code}' -m 90 -H "x-goog-api-key: $1" -H 'Content-Type: application/json' \
        -d '{"contents":[{"parts":[{"text":"What is the tallest building in the world right now? One line."}]}],"tools":[{"google_search":{}}]}' \
        "https://generativelanguage.googleapis.com/v1beta/models/${2}:generateContent")"
    if [ "$code" = 200 ]; then
        echo "OK $(jq '[.candidates[0].groundingMetadata.groundingChunks[]?] | length' "$out")"
    else
        echo "HTTP $code: $(jq -r '.error.message // "no message"' "$out" 2>/dev/null | head -c 300)"
    fi
    rm -f "$out"
}

step_gemini() {
    local k m r
    k="$(env_get GEMINI_API_KEY)"; m="$(env_get GEMINI_MODEL)"; m="${m:-gemini-3.8-flash}"
    if [ "$(env_get GEMINI_SKIPPED)" = yes ] && [ -z "$k" ]; then
        ok "Gemini: skipped earlier by you (checks run with Codex only; every post then needs your approval)"
        confirm "Set up Gemini now?" || { degrade "Gemini is not connected, so posts are checked by Codex only and each one needs your approval"; return 0; }
        env_set GEMINI_SKIPPED ""
    elif [ -n "$k" ]; then
        r="$(gemini_probe "$k" "$m")"
        case "$r" in OK\ [1-9]*) ok "Gemini: key works with live Google Search ($m)"; return 0;; esac
        warn "Gemini's saved key stopped working: $r"
    fi
    say "Gemini checks facts against live Google Search. It needs a Gemini API key:"
    say "open https://aistudio.google.com/apikey , sign in with your Google account, press"
    say "'Create API key', and copy it. (The link is on Telegram too.)"
    tg "Gemini: open this, sign in with Google, press Create API key, then copy the key:
https://aistudio.google.com/apikey"
    while :; do
        k="$(ask "Paste the Gemini API key here (or type skip):")"
        k="$(printf '%s' "$k" | tr -d '[:space:]')"
        if [ "$k" = skip ]; then
            env_set GEMINI_SKIPPED yes
            warn "Skipped. Until Gemini is set up, only Codex checks posts, so every post will wait for your own approval."
            degrade "Gemini is not connected, so posts are checked by Codex only and each one needs your approval"
            return 0
        fi
        say "Testing the key with a live Google Search question..."
        r="$(gemini_probe "$k" "$m")"
        case "$r" in
            OK\ [1-9]*) env_set GEMINI_API_KEY "$k"; env_set GEMINI_MODEL "$m"; ok "Gemini: works with live Google Search ($m)"; return 0;;
            OK*) warn "Gemini answered, but without Google Search sources.";;
            *) warn "Google said: $r";;
        esac
        say "Live Google Search checks need billing turned ON for this key: in Google AI Studio open"
        say "Billing (or 'Set up billing' next to the key) and add a card. Google lists 5,000 searches a"
        say "month included and charges a small amount per check after that. That is your call."
        say "Turn it on and paste the key again, or type skip."
    done
}

step_selftest() {
    if is_done selftest; then ok "Self-test passed earlier"; return 0; fi
    say "Proving the checks work: one post with planted errors must be caught by both checkers,"
    say "and one true post must pass. This uses a little of your Codex and Gemini allowance and"
    say "takes about 5 to 10 minutes."
    if as_user bash -c "cd '$WS' && bash tools/selftest.sh"; then
        done_mark selftest; ok "Self-test passed"; tg "Studio self-test passed: both checkers caught the planted errors, and a true post passed."
    else
        warn "The self-test did not pass. The reason is printed above (full log in $WS/logs/)."
        confirm "Continue anyway? (n = stop here; studio-setup will retry it)" || return 1
        degrade "The fact-check self-test did not pass (see $WS/logs/)"
    fi
}

step_picture() {
    if is_done picture; then ok "Picture test passed earlier"; return 0; fi
    say "Testing pictures end to end: Codex makes one small test picture and it is sent to your"
    say "Telegram. This uses a little of your Codex allowance and takes a few minutes."
    local t c p="$WS/posts/_picture-test"
    as_user mkdir -p "$p"
    as_user bash -c "cd '$WS' && bash tools/make_image.sh posts/_picture-test test.png 'A simple flat illustration of a microphone and a notebook on a desk, square, no text.' --replace" \
        || { warn "Codex could not make a picture."; as_user rm -rf "$p"; picture_skip; return $?; }
    t="$(env_get TELEGRAM_TOKEN)"; c="$(env_get TELEGRAM_CHAT_ID)"
    curl -fsS -m 120 "https://api.telegram.org/bot$t/sendDocument" --form-string "chat_id=$c" \
        -F "document=@$p/test.png" --form-string "caption=Studio picture test" >/dev/null 2>&1 \
        || warn "Telegram refused the picture."
    as_user rm -rf "$p"
    if confirm "Did a picture called test.png arrive on Telegram, and does it open?"; then
        done_mark picture; ok "Pictures work: made by Codex, delivered to your phone"
    else
        picture_skip
    fi
}

picture_skip() {
    confirm "Continue without pictures for now? (n = stop here; studio-setup will retry it)" || return 1
    degrade "Pictures are not working yet (run studio-setup to retry the picture test)"
    return 0
}

step_remote() {
    if is_done remote; then ok "Remote Control was approved earlier"; return 0; fi
    systemctl stop studio 2>/dev/null || true
    say "Connecting Studio to the Claude app. Claude asks one or two yes/no questions the first time;"
    say "they will appear here, and you answer them here."
    tmux kill-window -t :studio-rc 2>/dev/null || true
    tmux new-window -d -n studio-rc "sudo -u $U -H env HOME=$H PATH=$H/.local/bin:/usr/local/bin:/usr/bin:/bin CLAUDE_CODE_ARTIFACT_AUTO_OPEN=0 bash -c 'cd $WS && claude remote-control --name Studio --permission-mode acceptEdits'; sleep 600"
    local last="" pane quiet=0
    for _ in $(seq 1 90); do
        sleep 2
        pane="$(tmux capture-pane -p -J -t :studio-rc 2>/dev/null | grep -v '^[[:space:]]*$' | tail -8)"
        if printf '%s' "$pane" | grep -qiE '\(y/n\)|\[y/N\]|\(Y/n\)'; then
            quiet=0
            if [ "$pane" != "$last" ]; then
                last="$pane"
                printf '\n%s\n\n' "$pane" | sed 's/^/    | /'
                if confirm "Claude is asking the question above. Answer yes?"; then
                    tmux send-keys -t :studio-rc y Enter
                else
                    tmux send-keys -t :studio-rc n Enter
                fi
            fi
        else
            quiet=$((quiet + 1))
            [ "$quiet" -ge 8 ] && break   # 16 quiet seconds after the questions: it is running
        fi
    done
    printf '\n%s\n\n' "$(tmux capture-pane -p -J -t :studio-rc 2>/dev/null | grep -v '^[[:space:]]*$' | tail -6)" | sed 's/^/    | /'
    say "Now open the Claude app on your phone, go to the Code tab, and look for 'Studio'."
    if confirm "Do you see Studio in the Claude app?"; then
        tmux kill-window -t :studio-rc 2>/dev/null || true
        done_mark remote; ok "Studio appears in the Claude app"
    else
        warn "Not yet. What Claude printed is shown above. Run studio-setup to try again."
        tmux kill-window -t :studio-rc 2>/dev/null || true
        return 1
    fi
}

install_units() {
    local f
    for f in studio.service studio-alert.service studio-health.service studio-health.timer; do
        install -m 644 "$KIT/setup/$f" "/etc/systemd/system/$f"
    done
    systemctl daemon-reload
}

step_service() {
    install_units
    systemctl reset-failed studio 2>/dev/null || true
    systemctl enable --now studio.service studio-health.timer >/dev/null 2>&1
    systemctl restart studio
    sleep 25
    if ! systemctl is-active --quiet studio; then
        warn "Studio did not stay running. Its last words:"
        journalctl -u studio -n 15 --no-pager | sed 's/^/    /'
        return 1
    fi
    inv="$(systemctl show -p InvocationID --value studio)"   # this run only; old log lines do not count
    if journalctl -u studio _SYSTEMD_INVOCATION_ID="$inv" -n 60 --no-pager | grep -qiE '\(y/n\)|\[y/N\]|trust .*\?|not logged in|log ?in required'; then
        warn "Studio is running but stuck waiting for an answer or a sign-in. Its last words:"
        journalctl -u studio -n 15 --no-pager | sed 's/^/    /'
        return 1
    fi
    say "Last check, the real one: open the Claude app, Code tab, tap Studio, and type: hello"
    if confirm "Did Studio answer you?"; then
        ok "Studio runs on its own, answers from your phone, starts after a reboot, and restarts itself"
    else
        warn "Studio is running but did not answer. Its last words:"
        journalctl -u studio -n 20 --no-pager | sed 's/^/    /'
        return 1
    fi
}

step_ci_checks() {  # used only by the automatic test on GitHub (STUDIO_CI=1): no sign-ins there
    install_units
    systemd-analyze verify /etc/systemd/system/studio.service /etc/systemd/system/studio-health.timer \
        && ok "systemd accepts the service files" || { warn "systemd rejected a service file"; return 1; }
    as_user bash -c "cd '$WS' && python3 tools/test_studio.py" | tail -1
}

# ---------- run ----------
if [ "$CI" = 1 ]; then
    steps=(system tools workspace ci_checks)
else
    steps=(system tools workspace telegram claude_login codex_login gemini selftest picture remote service)
fi
declare -A names=([system]="Server user" [tools]="Install Claude Code and Codex" [workspace]="Studio folder"
       [telegram]="Telegram (how Studio reaches your phone)" [claude_login]="Sign in to Claude"
       [codex_login]="Sign in to Codex" [gemini]="Connect Gemini" [selftest]="Prove the checks work" [picture]="Pictures to your phone"
       [remote]="Connect Studio to the Claude app" [service]="Keep Studio running"
       [ci_checks]="Automatic checks")
n=${#steps[@]}
i=0
for s in "${steps[@]}"; do
    i=$((i + 1))
    title "Step $i of $n: ${names[$s]:-$s}"
    if ! "step_$s"; then
        echo
        warn "Setup paused at step $i. Nothing is lost: type  studio-setup  to continue from here."
        exit 1
    fi
done

title "Done"
if [ "$CI" != 1 ]; then
    if [ "${#DEGRADED[@]}" = 0 ]; then
        say "Studio is ready: every step was tested and passed."
        tg "Studio is ready. Every step was tested and passed. Open the Claude app, Code tab, tap Studio and say hello: on the first day it will interview you about your voice and platforms."
    else
        say "Studio is running, but these parts do NOT work yet:"
        for d in "${DEGRADED[@]}"; do warn "$d"; done
        say "Run studio-setup again any time to fix them."
        tg "Studio is running, but these parts do not work yet: $(printf '%s; ' "${DEGRADED[@]}")Run studio-setup to fix them."
    fi
    say "Open the Claude app, Code tab, tap Studio. On the first day it interviews you about your voice."
    say "If anything ever stops working, connect with Termius and type:  studio-setup"
fi
