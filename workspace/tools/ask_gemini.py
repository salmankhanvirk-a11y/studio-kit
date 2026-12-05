#!/usr/bin/env python3
"""A second opinion from Gemini, with live Google Search. NOT a fact-check (use review.sh).

    python3 tools/ask_gemini.py "what are people saying about X this week, with sources"

Prints the answer, then the Google sources it used. Good for trend research: but search results
show what is being written about, not on their own what is "trending".
"""
import os
import sys
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import studio_lib as L  # noqa: E402
from review_gemini import call, http_error, reply_text_and_sources  # noqa: E402


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    L.load_env()
    key, model = os.environ.get("GEMINI_API_KEY", ""), os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
    if not key:
        raise SystemExit("No Gemini API key is set (run: sudo studio-setup)")
    q = "Second opinion requested by the assistant that runs a journalist's studio. Answer briefly, cite sources.\n\n" + " ".join(sys.argv[1:])
    try:
        d = call(model, key, [{"text": q}], timeout=300)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"Gemini refused: {http_error(e)}")
    text, sources, _ = reply_text_and_sources(d)
    print(text.strip() or "(empty answer)")
    if sources:
        print("\nSources Gemini used:")
        for s in sources:
            print(f"- {s['title']}: {s['uri']}")
    else:
        print("\n(No Google sources: treat this answer as unsourced.)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
