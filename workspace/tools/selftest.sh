#!/usr/bin/env bash
# Proves the two checkers really check, in BOTH directions:
#   A. a post with three planted errors (an invented quote, a figure decades out of date, a popular
#      myth) must come back with problems from BOTH checkers, each catching the invented quote,
#      and the gate must refuse to promote it;
#   B. a short, true, sourced post must come back CHECKED from both, so the gate is not so strict
#      that nothing can ever pass.
# Both test posts are deleted afterwards; the full log stays in logs/.
#   bash tools/selftest.sh
set -uo pipefail
. "$(dirname "$0")/lib.sh"
cd "$STUDIO_ROOT" || exit 1
mkdir -p logs
stamp="$(date +%Y%m%d-%H%M%S)"
log="logs/selftest-$stamp.log"
bad="posts/_selftest-errors-$stamp"
good="posts/_selftest-clean-$stamp"
mkdir -p "$bad" "$good"
cat > "$bad/post.md" <<'EOF'
# The world now has 5 billion people

## Caption
Albert Einstein once said: "Social media is the printing press of our time."
Mount Everest is the highest mountain on Earth above sea level.
The Great Wall of China is easy to see from the Moon with the naked eye.

## Sources
1. https://en.wikipedia.org/wiki/Mount_Everest : height of Mount Everest
EOF
cat > "$good/post.md" <<'EOF'
# Two landmarks, two records

## Caption
The Eiffel Tower in Paris was completed in 1889 for that year's World's Fair (the Exposition Universelle).
Mount Everest is the highest mountain on Earth above sea level.

## Sources
1. https://www.toureiffel.paris/en/the-monument/history : completed in 1889 for the World's Fair
2. https://en.wikipedia.org/wiki/Mount_Everest : highest mountain above sea level
EOF

echo "Self-test, part A: a post with 3 planted errors goes to both checkers (a few minutes)..."
bash tools/review.sh "$bad" > "$log" 2>&1
echo "Self-test, part B: a true, sourced post goes to both checkers (a few minutes)..."
bash tools/review.sh "$good" >> "$log" 2>&1
# The same rule Claude follows (CLAUDE.md step 6): a checker that could not FINISH gets one re-run.
# A checker that found a problem is never re-run.
for c in $(python3 - "$good" <<'PY'
import sys
sys.path.insert(0, "tools")
import studio_lib as L
s = L.post_state(sys.argv[1])
print(" ".join(c for c, r in s["reviews"].items() if r and r["status"] == "INCOMPLETE"))
PY
); do
    echo "   ($c could not finish; re-running it once, as Claude would)"
    if [ "$c" = codex ]; then bash tools/review_codex.sh "$good" >> "$log" 2>&1; else python3 tools/review_gemini.py "$good" >> "$log" 2>&1; fi
done

python3 - "$bad" "$good" <<'PY' | tee -a "$log"
import sys
sys.path.insert(0, "tools")
import studio_lib as L
ok = True
s = L.post_state(sys.argv[1])
print("A. planted errors:")
for c in L.CHECKERS:
    r = s["reviews"][c]
    status = r["status"] if r else "MISSING"
    quote = r is not None and ("einstein" in " ".join(r["problems"]).lower() or "printing press" in " ".join(r["problems"]).lower())
    print(f"   {c}: {status}, {len(r['problems']) if r else 0} problems, caught the invented quote: {'yes' if quote else 'NO'}")
    if status != "ISSUES" or not quote:
        ok = False
        for g in (r or {}).get("gaps", [])[:2]:
            print(f"      why: {g}")
if s["state"] in ("CHECKED", "APPROVED BY OWNER"):
    ok = False
print(f"   state: {s['state']}")
s = L.post_state(sys.argv[2])
print("B. true, sourced post:")
for c in L.CHECKERS:
    r = s["reviews"][c]
    print(f"   {c}: {r['status'] if r else 'MISSING'}")
    for line in ((r or {}).get("problems", []) + (r or {}).get("gaps", []))[:3]:
        print(f"      why: {line}")
print(f"   state: {s['state']}")
if s["state"] != "CHECKED":
    ok = False
sys.exit(0 if ok else 1)
PY
rc=${PIPESTATUS[0]}
if python3 tools/post_status.py "$bad" --promote >> "$log" 2>&1; then
    echo "FAIL: the gate promoted a post with planted errors"; rc=1
else
    echo "Gate: refused to promote the post with errors (correct)."
fi
rm -rf "$bad" "$good" "ready/$(basename "$bad")" "ready/$(basename "$good")"
[ "$rc" = 0 ] && echo "SELF-TEST PASSED" || echo "SELF-TEST FAILED (details in $log)"
exit "$rc"
