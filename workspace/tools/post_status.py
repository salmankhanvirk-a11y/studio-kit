#!/usr/bin/env python3
"""Where a post stands, and the only door into ready/.

    python3 tools/post_status.py posts/<slug>                       plain-English status
    python3 tools/post_status.py --all                              one line per post
    python3 tools/post_status.py posts/<slug> --approve "<his words>"   his approval of THIS version
    python3 tools/post_status.py posts/<slug> --promote             copy into ready/ (CHECKED or APPROVED only)
    python3 tools/post_status.py --verify-ready ready/<slug>        is it still cleared to post? (send.sh uses this)
    python3 tools/post_status.py --hook                             Stop hook: is everything in ready/ genuine?

States: UNREVIEWED, NEEDS DECISION, CHECKED, APPROVED BY OWNER (see AGENTS.md section 3).
CHECKED means both reviews are complete for this exact version. It does not mean true, and it does
not mean "publish": that is his call.
"""
import glob
import json
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import studio_lib as L  # noqa: E402

READY = os.path.join(L.ROOT, "ready")


def ago(epoch):
    m = int((time.time() - epoch) / 60)
    return f"{m} min ago" if m < 90 else f"{m // 60} h ago"


def describe(post):
    s = L.post_state(post)
    out = [f"{post}: {s['state']} (version {s['sha'][:12]})"]
    for c in L.CHECKERS:
        r = s["reviews"][c]
        if not r:
            out.append(f"  {c.capitalize()}: not checked for this version")
            continue
        extra = f", {len(r.get('grounding') or [])} Google sources" if c == "gemini" and r["status"] != "INCOMPLETE" else ""
        out.append(f"  {c.capitalize()} ({ago(r['epoch'])}{extra}): {r['status']}")
        out += [f"    - {p}" for p in r["problems"]]
        out += [f"    - {g}" for g in r["gaps"]]
    shared = L.shared_sources(s["reviews"])
    if shared:
        out.append("  Both checkers relied on the same page(s), so these count as one source:")
        out += [f"    - {u}" for u in shared[:5]]
    if s["approval"]:
        out.append(f"  He approved this version {ago(s['approval']['epoch'])}: \"{s['approval']['words']}\""
                   f" (state when approved: {s['approval']['state_when_approved']})")
    if s["changed_since_last_review"]:
        out.append("  The post changed since its last check, so the old checks no longer count.")
    if s["state"] == "CHECKED" and s["stale"]:
        out.append(f"  The checks are {s['age_hours']:.0f} hours old. News moves: run tools/review.sh again before posting.")
    nxt = {
        "UNREVIEWED": f"Next: bash tools/review.sh {post}",
        "NEEDS DECISION": f"Next: fix and check again, or he approves as is: python3 tools/post_status.py {post} --approve \"<his words>\"",
        "CHECKED": f"Next: python3 tools/post_status.py {post} --promote",
        "APPROVED BY OWNER": f"Next: python3 tools/post_status.py {post} --promote",
    }[s["state"]]
    out.append(nxt)
    return s, "\n".join(out)


def approve(post, words):
    if not words.strip():
        raise SystemExit("Approval needs his exact words.")
    s = L.post_state(post)
    rec = {"package_sha": s["sha"], "words": words.strip(), "time": L.now_iso(), "epoch": time.time(),
           "state_when_approved": s["state"],
           "open_problems": [p for r in s["reviews"].values() if r for p in r["problems"] + r["gaps"]]}
    os.makedirs(L.reviews_dir(post), exist_ok=True)
    with open(os.path.join(L.reviews_dir(post), f"{s['sha'][:12]}.approval.json"), "w", encoding="utf-8") as f:
        json.dump(rec, f, indent=2, ensure_ascii=False)
    print(f"Recorded: he approved version {s['sha'][:12]} of {post}: \"{rec['words']}\"")


def verify_ready(path):
    """Is ready/<slug> exactly what was checked or approved, with the receipts to prove it?
    Returns (ok, label, reason). Used by the Stop hook and by send.sh just before sending."""
    if not os.path.isdir(path):
        return False, "NOT CLEARED", "not a folder"
    m = L.load_json(os.path.join(path, "MANIFEST.json"))
    if not m:
        return False, "NOT CLEARED", "no MANIFEST.json: it was put in ready/ by hand, not promoted"
    s = L.post_state(path)  # re-judges the receipts copied in at promotion
    if s["sha"] != m.get("package_sha"):
        return False, "NOT CLEARED", "its files changed after it was promoted"
    if s["state"] == "APPROVED BY OWNER":
        return True, "APPROVED BY OWNER", f"he approved this version: \"{s['approval']['words']}\""
    if s["state"] == "CHECKED":
        if s["stale"]:
            return False, "CHECKS EXPIRED", f"checked {s['age_hours']:.0f} hours ago; run the review again before posting"
        return True, "CHECKED", "both checkers passed this exact version"
    return False, "NOT CLEARED", f"its receipts do not show CHECKED or APPROVED (they show {s['state']})"


def promote(post):
    s = L.post_state(post)
    ok = s["state"] == "APPROVED BY OWNER" or (s["state"] == "CHECKED" and not s["stale"])
    if not ok:
        why = "its checks are more than 24 hours old" if s["state"] == "CHECKED" else f"it is {s['state']}"
        print(f"NOT promoted: {post} {why}.")
        print(describe(post)[1])
        return 1
    slug = os.path.basename(os.path.normpath(post))
    dest = os.path.join(READY, slug)
    if os.path.exists(dest):
        shutil.rmtree(dest)
    shutil.copytree(post, dest, ignore=shutil.ignore_patterns("reviews", "MANIFEST.json"))
    # the receipts for THIS version travel with it, so ready/ can prove itself later
    os.makedirs(os.path.join(dest, "reviews"))
    for f in glob.glob(os.path.join(L.reviews_dir(post), s["sha"][:12] + ".*")):
        shutil.copy2(f, os.path.join(dest, "reviews"))
    manifest = {"slug": slug, "package_sha": s["sha"], "state": s["state"], "promoted": L.now_iso(),
                "approval_words": (s["approval"] or {}).get("words", ""), "files": s["files"]}
    with open(os.path.join(dest, "MANIFEST.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
    ok, label, reason = verify_ready(dest)
    if not ok:
        shutil.rmtree(dest)
        print(f"NOT promoted: the copy did not verify ({reason}).")
        return 1
    print(f"PROMOTED: ready/{slug} is version {s['sha'][:12]} ({label}).")
    return 0


def hook():
    """Stop hook. Blocks the turn if ready/ holds anything that cannot prove it was promoted from a
    checked or approved version (hand-copied, edited afterwards, or with a homemade manifest).
    Expired checks are not blocked here; send.sh labels them when they are sent."""
    try:
        data = json.load(sys.stdin)
    except Exception:
        data = {}
    if data.get("stop_hook_active"):
        return 0  # already blocked once this turn; never trap the session
    bad = []
    try:
        for name in sorted(os.listdir(READY)):
            if name.startswith("."):
                continue
            path = os.path.join(READY, name)
            if not os.path.isdir(path):
                bad.append(f"ready/{name} is a loose file, not a promoted post")
                continue
            ok, label, reason = verify_ready(path)
            if not ok and label != "CHECKS EXPIRED":
                bad.append(f"ready/{name}: {reason}")
    except Exception:
        return 0  # fail open: a broken check must never wedge his session
    if bad:
        print(json.dumps({"decision": "block", "reason":
              "Not finished: " + "; ".join(bad) + ". Move it back into posts/, run bash tools/review.sh, "
              "then promote with python3 tools/post_status.py --promote. If you cannot, tell him plainly."}))
    return 0


def main():
    a = sys.argv[1:]
    if a == ["--hook"]:
        return hook()
    if len(a) == 2 and a[0] == "--verify-ready":
        ok, label, reason = verify_ready(a[1].rstrip("/"))
        print(f"{label}: {reason}")
        return 0 if ok else 1
    if a == ["--all"]:
        posts = sorted(p for p in os.listdir(os.path.join(L.ROOT, "posts"))
                       if not p.startswith(("_", ".")) and os.path.isdir(os.path.join(L.ROOT, "posts", p)))
        for p in posts:
            path = os.path.join("posts", p)
            try:
                print(f"{path}: {L.post_state(os.path.join(L.ROOT, path))['state']}")
            except SystemExit as e:
                print(f"{path}: {e}")
        return 0
    if not a or not os.path.isdir(a[0]):
        raise SystemExit(__doc__)
    post = a[0].rstrip("/")
    if len(a) == 1:
        print(describe(post)[1])
        return 0
    if a[1] == "--approve" and len(a) == 3:
        approve(post, a[2])
        return 0
    if a[1] == "--promote" and len(a) == 2:
        return promote(post)
    raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main())
