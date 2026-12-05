#!/usr/bin/env python3
"""Shared code for the studio's checking tools. Python standard library only.

A post is a folder (posts/<slug>/). Its VERSION is a sha256 over every file in it (names and
contents), except the reviews/ folder and MANIFEST.json. Any change to any file, one word or one
picture, is a new version, and every check and approval belongs to exactly one version.

Command line (used by the shell tools):
    studio_lib.py pack <post_dir> <out_dir>         write package.txt, prompt.txt, sha, images.txt
    studio_lib.py record <checker> <post_dir> <sha> [--reply F] [--log F] [--rc N] [--model M] [--error TEXT]
                                                    [--searches N] [--opened FILE of urls Codex opened]
"""
import concurrent.futures
import datetime
import glob
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
CHECKERS = ("codex", "gemini")
VERDICTS = {"SUPPORTED", "WRONG", "OUTDATED", "UNSUPPORTED", "MISLEADING", "QUOTE_UNVERIFIED", "OPINION"}
SKIP_NAMES = {"reviews", "MANIFEST.json"}
TEXT_EXT = {".md", ".txt", ".csv", ".json", ".srt", ".vtt"}
IMAGE_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
MAX_IMAGE_BYTES = 15 * 1024 * 1024
MAX_AGE_HOURS = float(os.environ.get("STUDIO_REVIEW_MAX_AGE_HOURS", "24"))


def load_env():
    """Read ~/.studio/studio.env (KEY="value" lines) into os.environ, without overriding."""
    path = os.path.expanduser(os.environ.get("STUDIO_ENV", "~/.studio/studio.env"))
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except FileNotFoundError:
        pass


def now_iso():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def file_sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def package_files(post_dir):
    out = []
    for dirpath, dirnames, filenames in os.walk(post_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_NAMES and not d.startswith("."))
        for fn in sorted(filenames):
            if fn in SKIP_NAMES or fn.startswith("."):
                continue
            out.append(os.path.relpath(os.path.join(dirpath, fn), post_dir))
    return sorted(out)


def package_sha(post_dir):
    files = package_files(post_dir)
    if not files:
        raise SystemExit(f"{post_dir} is empty or missing")
    h = hashlib.sha256()
    for rel in files:
        h.update(rel.encode() + b"\0" + file_sha(os.path.join(post_dir, rel)).encode() + b"\n")
    return h.hexdigest(), files


def package_text(post_dir):
    """Return (sha, files, images, text, unreadable). Images are sent to the checkers as pictures."""
    sha, files = package_sha(post_dir)
    name = os.path.basename(os.path.normpath(post_dir))
    parts = [f"POST PACKAGE: {name} (version {sha[:12]})"]
    images, unreadable = [], []
    for rel in files:
        path = os.path.join(post_dir, rel)
        ext = os.path.splitext(rel)[1].lower()
        if ext in IMAGE_MIME and os.path.getsize(path) <= MAX_IMAGE_BYTES:
            images.append(rel)
            parts.append(f"--- PICTURE: {rel} (attached; check what it shows and any text on it)")
        elif ext in TEXT_EXT:
            with open(path, encoding="utf-8", errors="replace") as f:
                parts.append(f"--- FILE: {rel}\n{f.read()}")
        else:
            unreadable.append(rel)
            parts.append(f"--- FILE THE TOOLS CANNOT SHOW YOU: {rel} (list it in not_checked)")
    return sha, files, images, "\n\n".join(parts), unreadable


def pictures_line(images):
    """Tells the checker exactly which pictures exist, so it neither invents nor misses any."""
    if not images:
        return "This package contains NO pictures. Do not mention pictures in not_checked."
    return f"This package contains {len(images)} picture(s), attached in this order: " + ", ".join(images) + "."


def review_prompt(images):
    with open(os.path.join(TOOLS, "review_prompt.md"), encoding="utf-8") as f:
        text = f.read()
    return text.replace("{{TODAY}}", datetime.date.today().isoformat()).replace("{{PICTURES}}", pictures_line(images))


def extract_json(text):
    """The first {...} object in a reply, tolerating code fences. None if there is none."""
    if not text:
        return None
    text = re.sub(r"^```(?:json)?\s*|\s*```\s*$", "", text.strip(), flags=re.M)
    try:
        return json.loads(text)
    except ValueError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except ValueError:
        return None


FIELD_TYPES = {"location": str, "claim": str, "verdict": str, "source_url": str, "evidence": str, "source_date": str,
               "event_date": str, "quote_attribution": str, "context": str, "original_source": str, "primary": bool}
TOP_TYPES = {"no_factual_claims": bool, "claims": list, "not_checked": list, "summary": str}
UA = "Mozilla/5.0 (X11; Linux x86_64) StudioFactCheck/1.0"
MIN_VERIFIED_WORDS = 6


def _words(text):
    text = html.unescape(str(text)).lower().replace("’", "'").replace("‘", "'")
    return re.findall(r"[a-z0-9À-ɏ؀-ۿ]+", text)


def _domain(url):
    m = re.match(r"^https?://([^/]+)", str(url or "").strip().lower())
    return re.sub(r"^www\.", "", m.group(1)).split(":")[0] if m else ""


def _norm_url(url):
    u = str(url or "").strip().split("#")[0].rstrip("/")
    return re.sub(r"^https?://(www\.)?", "", u, flags=re.I).lower()


def passage_in(passage, text_words):
    """True if the WHOLE passage appears in the text (case, punctuation and spacing ignored). An
    ellipsis splits it into parts and every part of 3+ words must appear. Six matching words are not
    enough: "built in 1999" must not pass against a page that says "built in 1889"."""
    hay = " " + " ".join(text_words) + " "
    parts = [_words(p) for p in re.split(r"\.\.\.|…|\[\s*\.\.\.\s*\]", str(passage))]
    parts = [p for p in parts if len(p) >= 3]
    if sum(len(p) for p in parts) < MIN_VERIFIED_WORDS:
        return False
    return all(" " + " ".join(p) + " " in hay for p in parts)


def verify_evidence(url, evidence, timeout=20):
    """Open the cited page and look for the WHOLE evidence passage on it. Returns (result, final_url):
      FOUND      the page opened and the passage is on it
      NOT_FOUND  the page opened and the passage is NOT on it (a red flag: misquoted or invented)
      MISSING    the page does not exist (404/410, no such site): the classic invented source
      BLOCKED    the site refuses automated reading (403, 429, paywall, timeout). Studio never disguises
                 itself to get past that; such a claim counts only with proof the checker retrieved
                 THAT page (see evaluate).
    A machine's claim that a page says something is not evidence until the page is seen to say it."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,*/*"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            final = r.geturl()
            raw = r.read(4_000_000).decode(r.headers.get_content_charset() or "utf-8", "replace")
    except urllib.error.HTTPError as e:
        return (f"MISSING (HTTP {e.code})" if e.code in (404, 410) else f"BLOCKED (HTTP {e.code})"), url
    except urllib.error.URLError as e:
        reason = str(getattr(e, "reason", e))
        if "Name or service not known" in reason or "nodename nor servname" in reason or "No address" in reason:
            return "MISSING (no such website)", url
        return f"BLOCKED ({reason[:60]})", url
    except Exception as e:
        return f"BLOCKED ({type(e).__name__})", url
    raw = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", raw)
    return ("FOUND" if passage_in(evidence, _words(re.sub(r"(?s)<[^>]+>", " ", raw))) else "NOT_FOUND"), final


def check_claim_evidence(claims, workers=6):
    """Adds _evidence_check / _evidence_page to every SUPPORTED claim, fetching pages in parallel."""
    todo = [c for c in claims if isinstance(c, dict) and isinstance(c.get("verdict"), str)
            and c["verdict"].strip().upper() == "SUPPORTED" and isinstance(c.get("source_url"), str)
            and c["source_url"].startswith(("http://", "https://")) and isinstance(c.get("evidence"), str)]
    if not todo:
        return
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(lambda c: verify_evidence(c["source_url"], c["evidence"]), todo))
    for c, (res, final) in zip(todo, results):
        c["_evidence_check"], c["_evidence_page"] = res, final


def format_errors(data):
    """The reply must match the schema in TYPE, not just have the fields. Returns a list of problems."""
    if not isinstance(data, dict):
        return ["the reply was not a JSON object"]
    errs = [f"'{k}' is missing or not a {t.__name__}" for k, t in TOP_TYPES.items() if not isinstance(data.get(k), t)]
    if isinstance(data.get("not_checked"), list) and not all(isinstance(x, str) for x in data["not_checked"]):
        errs.append("not_checked must be a list of text")
    for i, c in enumerate(data.get("claims") if isinstance(data.get("claims"), list) else [], 1):
        if not isinstance(c, dict):
            errs.append(f"claim {i} is not an object")
            continue
        bad = [k for k, t in FIELD_TYPES.items() if not isinstance(c.get(k), t)]
        if bad:
            errs.append(f"claim {i} has missing or wrongly typed fields: {', '.join(bad)}")
    return errs


def evaluate(data, checker, grounding, unreadable, retrieval=None):
    """Decide ONE attempt's status from its CONTENT, never from the checker's own say-so.

    PASS       the reply matches the schema in type; every factual claim is SUPPORTED and its WHOLE
               evidence passage was found on the cited page, or that page blocks automated reading AND
               the checker provably retrieved THAT page for THAT passage (Gemini: Google attributes a
               sentence containing the passage to that exact search result; Codex: its own log shows it
               opened that exact page); nothing left unchecked; Gemini's sources are its Google results
    ISSUES     at least one claim WRONG / OUTDATED / UNSUPPORTED / MISLEADING / QUOTE_UNVERIFIED
    INCOMPLETE anything malformed, missing, unverifiable or unchecked
    """
    retrieval = retrieval or {}
    errs = format_errors(data)
    if errs:
        return "INCOMPLETE", [], ["the checker's reply does not match the required format: " + "; ".join(errs[:3])]
    problems, gaps = [], []
    ground_uris = {_norm_url(g.get("uri", "")) for g in grounding or []}
    ground_domains = {_domain(g.get("uri", "")) for g in grounding or []}
    for g in grounding or []:
        t = str(g.get("title", "")).strip().lower()
        if "." in t and " " not in t:
            ground_domains.add(re.sub(r"^www\.", "", t))
    opened = {_norm_url(u) for u in retrieval.get("opened", [])}
    supports = retrieval.get("supports", [])
    facts = 0
    for i, c in enumerate(data["claims"], 1):
        verdict = c["verdict"].strip().upper()
        text, where = c["claim"].strip(), c["location"].strip()
        label = f"\"{text[:160]}\" ({where or '?'})"
        if verdict not in VERDICTS:
            gaps.append(f"no valid verdict for {label}")
            continue
        if not text or not where:
            gaps.append(f"claim {i} does not say what or where it is")
            continue
        if verdict == "OPINION":
            continue
        facts += 1
        url, evidence = c["source_url"].strip(), c["evidence"].strip()
        if verdict != "SUPPORTED":
            line = f"{verdict}: {label}"
            if c["context"].strip():
                line += f" | {c['context'].strip()[:300]}"
            if url:
                line += f" | source: {url}"
            problems.append(line)
            continue
        if not url.startswith(("http://", "https://")):
            gaps.append(f"marked SUPPORTED with no source link: {label}")
            continue
        if len(_words(evidence)) < MIN_VERIFIED_WORDS:
            gaps.append(f"marked SUPPORTED with no real evidence passage: {label}")
            continue
        if checker == "gemini" and not ({_domain(url), _domain(c.get("_evidence_page", ""))} & ground_domains):
            gaps.append(f"the source for {label} is not one of Gemini's Google results ({_domain(url)})")
            continue
        check = str(c.get("_evidence_check", "NOT VERIFIED"))
        if check == "FOUND":
            continue
        if check.startswith("BLOCKED"):
            if checker == "gemini" and _norm_url(url) in ground_uris and any(
                    _norm_url(url) in {_norm_url(u) for u in s.get("uris", [])}
                    and (passage_in(s.get("text", ""), _words(evidence)) or passage_in(evidence, _words(s.get("text", ""))))
                    for s in supports):
                continue  # Google itself attributes this passage to this exact result
            if checker == "codex" and _norm_url(url) in opened:
                continue  # Codex's own log shows it opened this exact page
            gaps.append(f"the cited page blocks automated reading and nothing shows the checker read that page for {label} ({url})")
        elif check.startswith("MISSING"):
            gaps.append(f"the cited page does not exist for {label} ({check}; {url})")
        else:
            gaps.append(f"the cited page does not contain the quoted evidence for {label} ({check}; {url})")
    if facts == 0 and not data["no_factual_claims"] and not problems:
        gaps.append("the checker listed no factual claims and did not say the post has none")
    gaps += [f"not checked: {x.strip()}" for x in data["not_checked"] if x.strip()]
    gaps += [f"not checked (the tools cannot open this file type): {x}" for x in unreadable]
    if checker == "gemini" and facts and not grounding:
        gaps.append("Gemini's answer was not grounded in Google Search, so its verdicts have no live sources")
    status = "ISSUES" if problems else ("INCOMPLETE" if gaps else "PASS")
    return status, problems, gaps


def inventory(rec):
    """How many things an attempt accounted for: factual claims plus items it could not check."""
    d = rec.get("reply")
    if format_errors(d):
        return 0
    return sum(1 for c in d["claims"] if c["verdict"].strip().upper() != "OPINION") + len(d["not_checked"])


def reviews_dir(post_dir):
    return os.path.join(post_dir, "reviews")


def attempts(post_dir, sha, checker):
    """Every stored attempt by this checker on this exact version, oldest first."""
    out = []
    for p in glob.glob(os.path.join(reviews_dir(post_dir), f"{sha[:12]}.{checker}.a*.json")):
        r = load_json(p)
        if r and r.get("package_sha") == sha and r.get("checker") == checker:
            out.append(r)
    return sorted(out, key=lambda r: int(r.get("attempt", 0)))


def record(post_dir, checker, sha, data=None, raw="", meta=None):
    """Store one attempt as a NEW file (attempts are never overwritten). The evidence pages are opened
    here, once, and each result is kept with its claim."""
    meta = meta or {}
    _, _, _, _, unreadable = package_text(post_dir)
    if isinstance(data, dict) and isinstance(data.get("claims"), list) and not meta.get("error"):
        check_claim_evidence(data["claims"])
    n = len(attempts(post_dir, sha, checker)) + 1
    rec = {
        "checker": checker, "package_sha": sha, "attempt": n, "time": now_iso(), "epoch": time.time(),
        "error": meta.get("error", ""), "model": meta.get("model", ""),
        "grounding": meta.get("grounding") or [], "unreadable": unreadable,
        "retrieval": {"opened": list(meta.get("opened") or []), "supports": list(meta.get("supports") or []),
                      "searches": int(meta.get("searches") or 0)},
        "reply": data if isinstance(data, dict) else None,
    }
    rec["status"], rec["problems"], rec["gaps"] = judge(rec)
    os.makedirs(reviews_dir(post_dir), exist_ok=True)
    base = os.path.join(reviews_dir(post_dir), f"{sha[:12]}.{checker}.a{n}")
    with open(base + ".raw.txt", "w", encoding="utf-8") as f:
        f.write(raw or meta.get("error", ""))
    with open(base + ".json", "w", encoding="utf-8") as f:
        json.dump(rec, f, indent=2, ensure_ascii=False)
    return rec


def judge(rec):
    """Re-derive one attempt's verdict from its stored evidence. A stored "status" is never trusted."""
    if rec.get("error"):
        return "INCOMPLETE", [], [f"{rec.get('checker', 'checker')} could not run: {rec['error']}"]
    return evaluate(rec.get("reply"), rec.get("checker", ""), rec.get("grounding") or [],
                    rec.get("unreadable") or [], rec.get("retrieval") or {})


def judge_checker(recs):
    """One checker's verdict on one version, from ALL its attempts, so a retry cannot re-roll a result:
    a problem found in any attempt stays; one retry may only finish what the first attempt could not,
    and only if it accounts for at least as many claims; more retries do not count."""
    judged = [(r,) + judge(r) for r in recs]
    problems = []
    for _, _, p, _ in judged:
        problems += [x for x in p if x not in problems]
    latest, status, _, gaps = judged[-1]
    if problems:
        return "ISSUES", problems, gaps, latest
    if status == "PASS" and len(judged) == 2:
        need, got = inventory(judged[0][0]), inventory(latest)
        if got < need:
            return "INCOMPLETE", [], [f"the retry accounted for {got} claims, fewer than the {need} the first attempt checked or could not check"], latest
    if status == "PASS" and len(judged) > 2:
        return "INCOMPLETE", [], [f"{len(judged) - 1} retries on the same version do not count; change the post or show him"], latest
    return status, [], gaps, latest


def load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def post_state(post_dir):
    """The one state of this exact version, plus everything needed to explain it.
    Works on a draft (posts/<slug>) and on a promoted copy (ready/<slug>, which carries its reviews)."""
    sha, files = package_sha(post_dir)
    recs = {}
    for c in CHECKERS:
        tries = attempts(post_dir, sha, c)
        if tries:
            status, problems, gaps, latest = judge_checker(tries)
            recs[c] = dict(latest, status=status, problems=problems, gaps=gaps, attempts=len(tries))
        else:
            recs[c] = None
    approval = load_json(os.path.join(reviews_dir(post_dir), f"{sha[:12]}.approval.json"))
    if not (approval and approval.get("package_sha") == sha and str(approval.get("words", "")).strip()):
        approval = None
    older = [p for p in glob.glob(os.path.join(reviews_dir(post_dir), "*.json")) if not os.path.basename(p).startswith(sha[:12])]
    done = [r for r in recs.values() if r]
    age_h = (time.time() - min(float(r.get("epoch", 0)) for r in done)) / 3600 if done else None
    if approval:
        state = "APPROVED BY OWNER"
    elif len(done) < len(CHECKERS):
        state = "UNREVIEWED"
    elif all(r["status"] == "PASS" for r in done):
        state = "CHECKED"
    else:
        state = "NEEDS DECISION"
    return {
        "sha": sha, "files": files, "state": state, "reviews": recs, "approval": approval,
        "changed_since_last_review": bool(older) and len(done) < len(CHECKERS),
        "age_hours": age_h, "stale": age_h is not None and age_h > MAX_AGE_HOURS,
    }


def shared_sources(recs):
    """Pages BOTH checkers leaned on. Agreement resting on one page is one source, not two."""
    def urls(r):
        out = set()
        for c in ((r or {}).get("reply") or {}).get("claims") or []:
            if isinstance(c, dict) and str(c.get("verdict", "")).upper() == "SUPPORTED":
                u = str(c.get("source_url", "")).strip().split("#")[0].rstrip("/")
                if u.startswith("http"):
                    out.add(re.sub(r"^https?://(www\.)?", "", u))
        return out
    sets = [urls(r) for r in recs.values() if r]
    return sorted(set.intersection(*sets)) if len(sets) == 2 else []


def _cli():
    args = sys.argv[1:]
    if not args:
        raise SystemExit(__doc__)
    if args[0] == "pack" and len(args) == 3:
        post_dir, out = args[1], args[2]
        sha, _, images, text, unreadable = package_text(post_dir)
        os.makedirs(out, exist_ok=True)
        with open(os.path.join(out, "package.txt"), "w", encoding="utf-8") as f:
            f.write(text)
        with open(os.path.join(out, "sha"), "w") as f:
            f.write(sha)
        with open(os.path.join(out, "images.txt"), "w") as f:
            f.write("".join(os.path.abspath(os.path.join(post_dir, i)) + "\n" for i in images))
        with open(os.path.join(out, "prompt.txt"), "w", encoding="utf-8") as f:
            f.write(review_prompt(images) + "\n\n" + text)
        return 0
    if args[0] == "record" and len(args) >= 4:
        checker, post_dir, sha = args[1], args[2], args[3]
        opts = {}
        rest = args[4:]
        while rest:
            k = rest.pop(0)
            opts[k.lstrip("-")] = rest.pop(0) if rest else ""
        raw = ""
        if opts.get("reply") and os.path.exists(opts["reply"]):
            with open(opts["reply"], encoding="utf-8", errors="replace") as f:
                raw = f.read()
        error = opts.get("error", "")
        if not error and opts.get("rc", "0") != "0":
            tail = ""
            if opts.get("log") and os.path.exists(opts["log"]):
                with open(opts["log"], encoding="utf-8", errors="replace") as f:
                    tail = " ".join(f.read().strip().splitlines()[-3:])[:400]
            error = f"exit code {opts['rc']}. {tail}".strip()
        if not error and not raw.strip():
            error = "it returned an empty answer"
        opened = []
        if opts.get("opened") and os.path.exists(opts["opened"]):
            with open(opts["opened"], encoding="utf-8", errors="replace") as f:
                opened = [u.strip() for u in f if u.strip()]
        rec = record(post_dir, checker, sha, None if error else extract_json(raw), raw,
                     {"model": opts.get("model", ""), "error": error, "searches": opts.get("searches", "0"), "opened": opened})
        print(f"{checker}: {rec['status']}")
        return 0
    raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(_cli())
