#!/usr/bin/env python3
"""Gemini checks one post package, grounded in Google Search (the API's google_search tool).

    python3 tools/review_gemini.py posts/<slug>

Two steps, because testing showed one does not work: asked to fill in the evidence form directly,
Gemini often answered true, easy claims from memory with ZERO searches (an ungrounded check).
  1. RESEARCH, with Google Search on: claim by claim, what the search results say, with sources.
  2. STRUCTURE, with search off: turn that research into the evidence form. No new facts allowed.
Gemini never sees Codex's answer. A verdict without Google Search grounding does not count
(studio_lib.evaluate marks it INCOMPLETE): an ungrounded "looks right" is a guess, not a check.
Needs GEMINI_API_KEY in ~/.studio/studio.env; GEMINI_MODEL picks the model (set during setup).
"""
import base64
import json
import os
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import studio_lib as L  # noqa: E402

API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

RESEARCH = """You are researching a social media post for a fact-check. Use Google Search to look up EVERY
factual claim in it, one at a time, including claims you are sure of: an answer from memory does not
count. For each claim write a short block:
CLAIM: the exact words from the post, and where they are (headline, caption, slide 2, picture ...)
FOUND: what your search results say about it, quoting the exact words from the page
SOURCE: the page title and its web address
DATES: when that page was published or updated, and when the event happened
ATTRIBUTION: for quotes, who said it, where and when, and whether you could confirm it
CONTEXT: anything missing that changes the meaning, or contrary evidence
ORIGINAL: who first reported or published it
Then list anything you could not look up. Plain text, no JSON.
"""

STRUCTURE = """Below is a fact-check RESEARCH NOTE written by a researcher who searched Google, then the list
of search results it used, then the post. Turn the note into ONE JSON object matching the schema. Use ONLY
what the note and the search results say; do not add facts of your own. Every source_url MUST be copied exactly
from the SEARCH RESULTS USED list (a page Google actually returned), never from the post's own sources
or from memory. If no search result supports a claim, its verdict is UNSUPPORTED. Copy evidence passages
exactly as the note quotes them. A title or phrase that only frames the post is OPINION, not not_checked. Reply with the JSON object and nothing else.
"""


def call(model, key, parts, timeout=600, search=True):
    body = {"contents": [{"role": "user", "parts": parts}]}
    if search:
        body["tools"] = [{"google_search": {}}]
    req = urllib.request.Request(API.format(model=model), data=json.dumps(body).encode(),
                                 headers={"x-goog-api-key": key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def reply_text_and_sources(d):
    cand = (d.get("candidates") or [{}])[0]
    text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []) if not p.get("thought"))
    gm = cand.get("groundingMetadata") or {}
    sources = [{"uri": c["web"].get("uri", ""), "title": c["web"].get("title", "")}
               for c in gm.get("groundingChunks", []) if isinstance(c, dict) and c.get("web")]
    return text, sources, gm.get("webSearchQueries", [])


def supports_of(d):
    """Google's own attribution: which sentence of the answer came from which search result."""
    cand = (d.get("candidates") or [{}])[0]
    gm = cand.get("groundingMetadata") or {}
    chunks = [c.get("web", {}).get("uri", "") if isinstance(c, dict) else "" for c in gm.get("groundingChunks", [])]
    out = []
    for s in gm.get("groundingSupports", []) or []:
        idx = [i for i in s.get("groundingChunkIndices", []) if isinstance(i, int) and 0 <= i < len(chunks)]
        text = (s.get("segment") or {}).get("text", "")
        if text and idx:
            out.append({"text": text, "uris": [chunks[i] for i in idx]})
    return out


def http_error(e):
    detail = ""
    try:
        detail = json.loads(e.read()).get("error", {}).get("message", "")
    except Exception:
        pass
    return f"HTTP {getattr(e, 'code', '?')} {detail}".strip()[:400]


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    post = sys.argv[1].rstrip("/")
    if not os.path.isfile(os.path.join(post, "post.md")):
        raise SystemExit(f"No post.md in {post}")
    L.load_env()
    key, model = os.environ.get("GEMINI_API_KEY", ""), os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
    sha, _, images, text, _ = L.package_text(post)
    if not key:
        L.record(post, "gemini", sha, meta={"error": "no Gemini API key is set (run: studio-setup)", "model": model})
        print("gemini: INCOMPLETE (no API key)")
        return 2
    with open(os.path.join(L.TOOLS, "review_schema.json"), encoding="utf-8") as f:
        schema = f.read()
    research_parts = [{"text": RESEARCH + "\n" + L.pictures_line(images) + "\n\n" + text}]
    for rel in images:
        with open(os.path.join(post, rel), "rb") as f:
            research_parts.append({"text": f"PICTURE: {rel}"})
            research_parts.append({"inline_data": {"mime_type": L.IMAGE_MIME[os.path.splitext(rel)[1].lower()],
                                                   "data": base64.b64encode(f.read()).decode()}})
    print(f"Gemini ({model}) is checking {post} (version {sha[:12]}) with Google Search...")
    research, sources, queries, supports = "", [], [], []
    try:
        supports = []
        for _ in range(2):  # one retry if it still answered without searching
            rd = call(model, key, research_parts)
            research, sources, queries = reply_text_and_sources(rd)
            supports = supports_of(rd)
            if sources:
                break
        listing = "\n".join(f"- {s['title']}: {s['uri']}" for s in sources) or "- (none)"
        d = call(model, key, [{"text": STRUCTURE + "\n" + L.review_prompt(images) + "\nJSON schema:\n" + schema
                               + "\n\nRESEARCH NOTE:\n" + research + "\n\nSEARCH RESULTS USED:\n" + listing
                               + "\n\nTHE POST:\n" + text}], search=False)
    except urllib.error.HTTPError as e:
        L.record(post, "gemini", sha, meta={"error": http_error(e), "model": model})
        print(f"gemini: INCOMPLETE ({http_error(e)})")
        return 2
    except Exception as e:  # network down, timeout
        L.record(post, "gemini", sha, meta={"error": f"{type(e).__name__}: {e}"[:300], "model": model})
        print(f"gemini: INCOMPLETE ({type(e).__name__})")
        return 2
    reply, _, _ = reply_text_and_sources(d)
    meta = {"model": model, "grounding": sources, "queries": queries, "supports": supports}
    if not reply.strip():
        meta = {"error": "empty answer: " + json.dumps(d)[:300], "model": model}
    rec = L.record(post, "gemini", sha, L.extract_json(reply),
                   "RESEARCH NOTE:\n" + research + "\n\nJSON:\n" + reply, meta)
    print(f"gemini: {rec['status']} ({len(sources)} Google sources)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
