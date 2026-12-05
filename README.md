# Studio: Claude, Codex and Gemini working together, driven from a phone

A small always-on server runs a content studio for a journalist and creator:

- **Claude** (Claude Code) runs it: plans, researches, drafts, keeps the calendar. He talks to it
  from the **Claude app on his phone** (Code tab, "Studio"), through Remote Control.
- **Codex** (his ChatGPT plan) checks every post independently with live web search, and makes pictures.
- **Gemini** (a Gemini API key) checks every post independently, grounded in Google Search.
- A post is only **CHECKED** when both checked that exact version and every claim has a source and
  an evidence passage. He decides what gets published; nothing is ever posted automatically.
- Finished posts and pictures arrive on his **Telegram**, through a private bot only he uses.

## Install (once, from the phone)

On a fresh Ubuntu 24.04 server with 4 GB of memory, connected as root:

    curl -fsSLo studio-install.sh https://raw.githubusercontent.com/salmankhanvirk-a11y/studio-kit/main/install.sh
    bash studio-install.sh

The wizard walks through every step and can be resumed any time with `studio-setup`.
Health check: `studio-doctor`. Fix anything: `studio-setup`.

## What it needs

- A Claude plan that includes Claude Code (Pro or higher)
- A ChatGPT plan that includes Codex (Plus or higher)
- A Gemini API key from Google AI Studio, with billing on (live Google Search checks are not in the free tier)
- Telegram, and an SSH app on the phone for the one-time setup (Termius)
