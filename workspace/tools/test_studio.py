#!/usr/bin/env python3
"""Offline tests for the gate: no AI calls, no network (opening the cited page is simulated, and a fake
Telegram records what send.sh delivers). Run: python3 tools/test_studio.py
Every bypass Codex found in its two reviews (2026-12-05) is a test here, so none can come back."""
import glob
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
FAILS = []
EV = "The page says exactly this fact about the tower here."


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def claim(verdict="SUPPORTED", url="https://example.org/a", evidence=EV, **kw):
    c = {"location": "caption", "claim": "x is y", "verdict": verdict, "source_url": url, "evidence": evidence,
         "source_date": "", "event_date": "", "quote_attribution": "", "context": "", "original_source": "",
         "primary": True, "_evidence_check": "FOUND"}
    c.update(kw)
    return c


def reply(*claims, **kw):
    d = {"no_factual_claims": False, "claims": list(claims), "not_checked": [], "summary": ""}
    d.update(kw)
    return d


def main():
    tmp = tempfile.mkdtemp()
    ws = os.path.join(tmp, "studio")
    shutil.copytree(os.path.dirname(HERE), ws, ignore=shutil.ignore_patterns("posts", "ready", "reviews", "logs"))
    os.makedirs(os.path.join(ws, "posts"))
    os.makedirs(os.path.join(ws, "ready"))
    sys.path.insert(0, os.path.join(ws, "tools"))
    import studio_lib as L
    # simulate opening the cited page
    L.verify_evidence = lambda url, ev, timeout=20: (
        ("NOT_FOUND", url) if "NOTONPAGE" in ev else ("BLOCKED (HTTP 403)", url) if "blocked.example" in url
        else ("MISSING (HTTP 404)", url) if "gone.example" in url else ("FOUND", url))
    post = os.path.join(ws, "posts", "p1")
    os.makedirs(post)
    with open(os.path.join(post, "post.md"), "w") as f:
        f.write("# Headline\nA fact.\n")
    ps = [sys.executable, os.path.join(ws, "tools", "post_status.py")]
    G = [{"uri": "https://example.org/a", "title": "example.org"}]

    # a fake Telegram that records what send.sh delivers (or refuses everything when told to)
    got, mode = [], {"fail": False}

    class FakeTelegram(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8", "replace")
            if mode["fail"]:
                self.send_response(500); self.end_headers(); return
            got.append(body)
            self.send_response(200); self.end_headers(); self.wfile.write(b'{"ok":true}')

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), FakeTelegram)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    envf = os.path.join(tmp, "studio.env")
    with open(envf, "w") as f:
        f.write('TELEGRAM_TOKEN="fake"\nTELEGRAM_CHAT_ID="1"\n')
    senv = dict(os.environ, STUDIO_ENV=envf, STUDIO_TG_API=f"http://127.0.0.1:{srv.server_port}")

    def send(target):
        got.clear()
        r = subprocess.run(["bash", os.path.join(ws, "tools", "send.sh"), target], cwd=ws, env=senv, capture_output=True, text=True)
        return "\n".join(got), r

    def latest(base, sha, c):
        return sorted(glob.glob(os.path.join(base, "reviews", f"{sha[:12]}.{c}.a*.json")))[-1]

    # --- the version fingerprint
    v1, _ = L.package_sha(post)
    os.makedirs(os.path.join(post, "reviews"))
    with open(os.path.join(post, "reviews", "x.json"), "w") as f:
        f.write("{}")
    check("reviews/ does not change the version", L.package_sha(post)[0] == v1)
    with open(os.path.join(post, "cover.png"), "wb") as f:
        f.write(b"\x89PNG fake")
    check("adding a picture changes the version", L.package_sha(post)[0] != v1)
    os.remove(os.path.join(post, "cover.png"))
    os.remove(os.path.join(post, "reviews", "x.json"))

    # --- evaluate(): the verdict comes from the evidence
    ev = lambda d, who="codex", g=(), u=(), r=None: L.evaluate(d, who, list(g), list(u), r)[0]
    check("complete, supported, evidence found = PASS", ev(reply(claim())) == "PASS")
    check("WRONG claim = ISSUES", ev(reply(claim("WRONG"))) == "ISSUES")
    check("QUOTE_UNVERIFIED = ISSUES", ev(reply(claim("QUOTE_UNVERIFIED"))) == "ISSUES")
    check("SUPPORTED with no link = INCOMPLETE", ev(reply(claim(url=""))) == "INCOMPLETE")
    check("SUPPORTED with no evidence = INCOMPLETE", ev(reply(claim(evidence=""))) == "INCOMPLETE")
    check("SUPPORTED with a 3-word 'evidence' = INCOMPLETE", ev(reply(claim(evidence="built in 1889"))) == "INCOMPLETE")
    check("evidence not on the cited page = INCOMPLETE", ev(reply(claim(_evidence_check="NOT_FOUND"))) == "INCOMPLETE")
    check("cited page does not exist (404) = INCOMPLETE", ev(reply(claim(_evidence_check="MISSING (HTTP 404)"))) == "INCOMPLETE")
    check("evidence never verified = INCOMPLETE", ev(reply({k: v for k, v in claim().items() if k != "_evidence_check"})) == "INCOMPLETE")
    check("unreadable reply = INCOMPLETE", ev(None) == "INCOMPLETE")
    check("lowercase verdict still read", ev(reply(claim("wrong"))) == "ISSUES")
    check("made-up verdict = INCOMPLETE", ev(reply(claim("PROBABLY"))) == "INCOMPLETE")
    check("not_checked item = INCOMPLETE", ev(reply(claim(), not_checked=["the video"])) == "INCOMPLETE")
    check("missing not_checked list = INCOMPLETE", ev({k: v for k, v in reply(claim()).items() if k != "not_checked"}) == "INCOMPLETE")
    check("unreadable file type = INCOMPLETE", ev(reply(claim()), u=["clip.mp4"]) == "INCOMPLETE")
    check("Gemini without Search grounding = INCOMPLETE", ev(reply(claim()), "gemini") == "INCOMPLETE")
    check("Gemini with matching grounding = PASS", ev(reply(claim()), "gemini", G) == "PASS")
    check("no claims and no 'none' flag = INCOMPLETE", ev(reply()) == "INCOMPLETE")
    check("opinion-only post flagged as such = PASS",
          ev(reply(claim("OPINION", url="", evidence=""), no_factual_claims=True)) == "PASS")
    check("JSON inside a code fence is read", L.extract_json('```json\n{"a": 1}\n```') == {"a": 1})

    # --- review 1 bypasses
    bare = {"verdict": "SUPPORTED", "source_url": "https://example.org/a", "evidence": EV, "_evidence_check": "FOUND"}
    check("BYPASS 1a: supported claim missing its fields = INCOMPLETE", ev(reply(bare)) == "INCOMPLETE")
    check("BYPASS 1b: no_factual_claims given as the text \"false\" = INCOMPLETE",
          ev({"claims": [], "no_factual_claims": "false", "not_checked": [], "summary": ""}) == "INCOMPLETE")
    check("BYPASS 1c: claim with empty text = INCOMPLETE", ev(reply(claim(claim="", location=""))) == "INCOMPLETE")
    check("BYPASS 2: Gemini source unrelated to its Google results = INCOMPLETE",
          ev(reply(claim(url="https://invented.example/story")), "gemini", [{"uri": "https://weather.com/x", "title": "weather.com"}]) == "INCOMPLETE")
    # --- review 2 bypasses
    blocked = claim(url="https://blocked.example/story", _evidence_check="BLOCKED (HTTP 403)")
    check("R2 BYPASS 1a: blocked page + Codex ran an unrelated search = INCOMPLETE",
          ev(reply(blocked), r={"searches": 1, "opened": ["https://other.example/page"]}) == "INCOMPLETE")
    check("blocked page + Codex's log shows it opened THAT page = PASS",
          ev(reply(blocked), r={"searches": 1, "opened": ["https://blocked.example/story/"]}) == "PASS")
    GB = [{"uri": "https://blocked.example/story", "title": "blocked.example"}, {"uri": "https://blocked.example/weather", "title": "blocked.example"}]
    check("R2 BYPASS 1b: blocked page + Gemini has another result on that site, no attribution = INCOMPLETE",
          ev(reply(claim(url="https://blocked.example/story", _evidence_check="BLOCKED (HTTP 403)")), "gemini", GB,
             r={"supports": [{"text": "It will rain on Tuesday in the north of the country.", "uris": ["https://blocked.example/weather"]}]}) == "INCOMPLETE")
    check("blocked page + Google attributes the passage to that exact result = PASS",
          ev(reply(claim(url="https://blocked.example/story", _evidence_check="BLOCKED (HTTP 403)")), "gemini", GB,
             r={"supports": [{"text": EV, "uris": ["https://blocked.example/story"]}]}) == "PASS")
    page = L._words("The tower was built in 1889 for the fair. It is 330 metres tall today.")
    check("R2 BYPASS 2: a quote with 1889 changed to 1999 is NOT found on the page",
          not L.passage_in("The tower was built in 1999 for the fair. It is 330 metres tall today.", page))
    check("the exact quote IS found (case, punctuation, spacing ignored)",
          L.passage_in("the tower was BUILT in 1889, for the fair.  It is 330 metres tall today", page))
    check("a quote with an ellipsis is found only if every part is on the page",
          L.passage_in("The tower was built in 1889 ... It is 330 metres tall", page)
          and not L.passage_in("The tower was built in 1889 ... It is 500 metres tall", page))
    check("R2 BYPASS 6: claim null / location null / primary as text = INCOMPLETE",
          ev(reply(claim(claim=None, location=None, primary="not a boolean"))) == "INCOMPLETE")
    check("R2 BYPASS 6b: summary missing = INCOMPLETE", ev({k: v for k, v in reply(claim()).items() if k != "summary"}) == "INCOMPLETE")

    # --- the state machine (record() opens pages through the simulated verify_evidence)
    st = lambda p=post: L.post_state(p)["state"]
    check("fresh post = UNREVIEWED", st() == "UNREVIEWED")
    good = lambda n=1: reply(*[claim(claim=f"fact {i}", _evidence_check=None) for i in range(n)])
    L.record(post, "codex", v1, good(), "{}")
    check("one checker only = UNREVIEWED", st() == "UNREVIEWED")
    L.record(post, "gemini", v1, good(), "{}", {"grounding": G})
    check("both PASS = CHECKED", st() == "CHECKED", str(L.post_state(post)["reviews"]["gemini"]["gaps"]))
    check("shared source detected", L.shared_sources(L.post_state(post)["reviews"]) == ["example.org/a"])
    check("attempts are kept, never overwritten", len(glob.glob(os.path.join(post, "reviews", "*.a*.json"))) == 2)

    # R2 BYPASS 3: retries cannot re-roll a result
    def newpost(name):
        p = os.path.join(ws, "posts", name)
        os.makedirs(p)
        with open(os.path.join(p, "post.md"), "w") as f:
            f.write(f"# {name}\n")
        return p, L.package_sha(p)[0]
    p2, v2 = newpost("p2")
    L.record(p2, "gemini", v2, good(), "{}", {"grounding": G})
    L.record(p2, "codex", v2, reply(claim(claim="fact 0", _evidence_check=None), claim(claim="fact 1", _evidence_check=None),
                                   not_checked=["fact 2: page timed out"]), "{}")
    check("first attempt could not check one claim = NEEDS DECISION", st(p2) == "NEEDS DECISION")
    L.record(p2, "codex", v2, good(2), "{}")
    check("R2 BYPASS 3: a retry that drops the unchecked claim does not pass", st(p2) == "NEEDS DECISION",
          str(L.post_state(p2)["reviews"]["codex"]["gaps"]))
    p3, v3x = newpost("p3")
    L.record(p3, "gemini", v3x, good(), "{}", {"grounding": G})
    L.record(p3, "codex", v3x, None, "", {"error": "connection reset"})
    L.record(p3, "codex", v3x, good(2), "{}")
    check("one retry after a failed run that checks everything = CHECKED", st(p3) == "CHECKED")
    L.record(p3, "codex", v3x, good(2), "{}")
    check("a second retry on the same version does not count", st(p3) == "NEEDS DECISION")
    p4, v4x = newpost("p4")
    L.record(p4, "gemini", v4x, good(), "{}", {"grounding": G})
    L.record(p4, "codex", v4x, reply(claim("WRONG")), "{}")
    L.record(p4, "codex", v4x, good(), "{}")
    check("a problem found once stays, even if a re-run passes", st(p4) == "NEEDS DECISION"
          and L.post_state(p4)["reviews"]["codex"]["status"] == "ISSUES")

    L.record(post, "codex", v1, reply(claim(evidence="Words NOTONPAGE that the page never says at all.")), "{}")
    check("record() opens the page: evidence not found = not CHECKED", st() == "NEEDS DECISION")
    for p in glob.glob(os.path.join(post, "reviews", f"{v1[:12]}.codex.a*")):
        os.remove(p)
    L.record(post, "codex", v1, good(), "{}")

    # BYPASS 3b (review 1): a receipt edited to say PASS, with no evidence behind it, is re-judged
    rp = latest(post, v1, "codex")
    forged = json.load(open(rp))
    forged["status"] = "PASS"
    forged["reply"]["claims"][0]["evidence"] = ""
    json.dump(forged, open(rp, "w"))
    check("BYPASS 3b: a receipt saying PASS without evidence is re-judged, not trusted", st() == "NEEDS DECISION")
    for p in glob.glob(os.path.join(post, "reviews", f"{v1[:12]}.codex.a*")):
        os.remove(p)
    L.record(post, "codex", v1, good(), "{}")

    r = subprocess.run(ps + [post, "--promote"], capture_output=True, text=True)
    check("CHECKED promotes", r.returncode == 0 and os.path.isfile(os.path.join(ws, "ready", "p1", "MANIFEST.json")), r.stdout + r.stderr)
    check("the promoted copy carries its receipts", bool(glob.glob(os.path.join(ws, "ready", "p1", "reviews", f"{v1[:12]}.codex.a*.json"))))
    vr = lambda p: subprocess.run(ps + ["--verify-ready", p], capture_output=True, text=True)
    check("a fresh promotion verifies for sending", vr(os.path.join(ws, "ready", "p1")).returncode == 0)
    out, r = send("ready/p1")
    check("a checked post is delivered labelled CHECKED", "[CHECKED] p1" in out and r.returncode == 0, out.split('name="text"')[-1][:160])
    out, r = send("posts/p1")
    check("a draft is delivered labelled DRAFT, NOT CHECKED", "[DRAFT, NOT CHECKED] p1" in out and r.returncode == 0)
    mode["fail"] = True
    out, r = send("ready/p1")
    mode["fail"] = False
    check("R2 BYPASS 5: a failed delivery exits non-zero and names what did not arrive",
          r.returncode != 0 and "Did NOT arrive" in r.stdout, r.stdout)

    hook = lambda payload="{}": subprocess.run(ps + ["--hook"], input=payload, capture_output=True, text=True).stdout
    check("hook silent when ready/ is genuine", hook().strip() == "")
    with open(os.path.join(ws, "ready", "p1", "post.md"), "a") as f:
        f.write("edited after promotion\n")
    out = hook()
    check("hook blocks a post edited inside ready/", '"block"' in out and "changed after" in out, out)
    check("hook never blocks twice in one turn", hook('{"stop_hook_active": true}').strip() == "")
    check("send-time check refuses an edited ready post", vr(os.path.join(ws, "ready", "p1")).returncode == 1)
    shutil.rmtree(os.path.join(ws, "ready", "p1"))
    hand = os.path.join(ws, "ready", "handmade")
    os.makedirs(hand)
    with open(os.path.join(hand, "post.md"), "w") as f:
        f.write("x")
    check("hook blocks a post copied into ready/ by hand", "by hand" in hook())
    json.dump({"package_sha": L.package_sha(hand)[0]}, open(os.path.join(hand, "MANIFEST.json"), "w"))
    out = hook()
    check("BYPASS 3a: homemade manifest without receipts is blocked", '"block"' in out and "receipts" in out, out)
    shutil.rmtree(hand)

    with open(os.path.join(post, "post.md"), "a") as f:
        f.write("One more word.\n")
    s = L.post_state(post)
    check("editing voids the checks", s["state"] == "UNREVIEWED" and s["changed_since_last_review"])
    v3 = s["sha"]
    L.record(post, "codex", v3, reply(claim("WRONG")), "{}")
    L.record(post, "gemini", v3, good(), "{}", {"grounding": G})
    check("one checker finds a problem = NEEDS DECISION", st() == "NEEDS DECISION")
    r = subprocess.run(ps + [post, "--promote"], capture_output=True, text=True)
    check("NEEDS DECISION does not promote", r.returncode == 1 and not os.path.exists(os.path.join(ws, "ready", "p1")))
    r = subprocess.run(ps + [post, "--approve", ""], capture_output=True, text=True)
    check("approval without his words is refused", r.returncode != 0)
    subprocess.run(ps + [post, "--approve", "my own interview, post it"], capture_output=True, text=True)
    check("his approval = APPROVED BY OWNER", st() == "APPROVED BY OWNER")
    r = subprocess.run(ps + [post, "--promote"], capture_output=True, text=True)
    check("APPROVED BY OWNER promotes", r.returncode == 0, r.stdout)
    check("an approved promotion verifies for sending", vr(os.path.join(ws, "ready", "p1")).returncode == 0)
    with open(os.path.join(post, "post.md"), "a") as f:
        f.write("And another.\n")
    check("editing voids his approval too", st() == "UNREVIEWED")

    # BYPASS 4 (review 1): checks that expired after promotion are refused at send time
    v4 = L.post_state(post)["sha"]
    L.record(post, "codex", v4, good(), "{}")
    L.record(post, "gemini", v4, good(), "{}", {"grounding": G})
    r = subprocess.run(ps + [post, "--promote"], capture_output=True, text=True)
    check("fresh CHECKED promotes again", r.returncode == 0, r.stdout)
    for c in ("codex", "gemini"):
        for base in (post, os.path.join(ws, "ready", "p1")):
            p = latest(base, v4, c)
            rec = json.load(open(p))
            rec["epoch"] = time.time() - 25 * 3600
            json.dump(rec, open(p, "w"))
    s = L.post_state(post)
    check("25-hour-old checks are stale", s["state"] == "CHECKED" and s["stale"])
    r = subprocess.run(ps + [post, "--promote"], capture_output=True, text=True)
    check("stale CHECKED does not promote", r.returncode == 1 and "24 hours" in r.stdout, r.stdout)
    r = vr(os.path.join(ws, "ready", "p1"))
    check("BYPASS 4: send-time check refuses expired checks", r.returncode == 1 and "EXPIRED" in r.stdout, r.stdout)
    out, r = send("ready/p1")
    check("BYPASS 4: an expired ready post is delivered labelled NOT CLEARED", "[NOT CLEARED (" in out and "[CHECKED]" not in out)
    check("expired checks alone do not block the Stop hook", hook().strip() == "")

    srv.shutdown()
    shutil.rmtree(tmp)
    print(f"\n{'ALL PASS' if not FAILS else str(len(FAILS)) + ' FAILED'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
