# Changelog

What changed for the people using AIStation, newest first. (Made 2027-01-01 from the git history; kept up to date
from now on.)

## 0.16.2 (2027-01-01)
- Local builds: `aistationd.py --push-local` sends the commander's checkout to the hub after the full test suite
  passes, as "<version> build N", and the hub hands it out like a release; `--allow-push` on the hub says from which
  machine. No GitHub release needed for every small change.
- `--wol-check`: a missing `--ethtool` file is said in plain words (was a traceback), and the PCI wakeup problem
  comes with the exact commands (now, and a udev rule to keep it).

## 0.16.1 (2027-01-01)
- Spellcheck in the OpenCode tab's prompt box: red lines under unknown words, right-click for suggestions and "Add
  to dictionary". Settings > Spellcheck picks the language (Auto or a dictionary in `/usr/share/dict`). Common
  English words come first among equal suggestions.
- OpenCode tab: the conversation sits in a centred column, with a width button (500 px to the full width; saved).
  Code blocks have a Copy button and stay inside the column. Tool calls are one grey line each, and a click shows
  their details. Your messages are in a tinted box. A View menu shows or hides tool calls and status notes and
  switches to compact spacing.
- Fixed: text in the OpenCode tab jumped to the left edge while scrolling (opened tool details).
- OpenCode tab: **Export** saves the whole session as an AIStation session file plus a Markdown copy, into
  `<results folder>/sessions/`.
- New **Offline work** tab: start and stop the overnight queue (Start, Stop safely, Stop now), and switch on your
  own projects so their task cards (`.ai/offline/*.md`) go out as read-only agent jobs, with the results filed
  in `.ai/offline/results/`.
- Simple screen: a session pane (left, right or off) shows the picked OpenCode session's results.
- OpenCode tab: lists have hanging indents (a wrapped bullet lines up with its text) and tables show in aligned
  columns.
- Helpers' records: a slightly wrong file name is fixed (and the helper told how) instead of refused; a name that
  is a path is still refused.
- Review pairs: a reviewer who says what the card requires must quote the card, or the finding can't block.
- The overnight queue checks its models exist before every pass (a renamed model no longer burns the passes), and
  qualifies the new aifold variants (reap24 chosen).
- The tabs moved from the top into a sidebar on the left: it shrinks to icons on a narrow window (Settings > Tabs:
  Auto, always names, always icons), hides with its button, and a little tab at the left edge brings it back.
- `aistationd.py --wol-check`: is this machine ready to be woken by Wake-on-LAN (card, NetworkManager, PCI
  wakeup), with the exact command for whatever isn't.
- A CHANGELOG (this file), and VISION.md updated: the long-term goal (AIStation's own runner and sessions,
  replacing OpenCode), unattended project work in scope, the decision on fine-tuning.
- `aistationd.py --cull-screenshots` removes the oldest screenshots over the limits now, instead of waiting for
  the daily run.

## 0.16.0 (2027-01-01)
- The OpenCode tab shows Markdown formatted: headings, bold, lists, links and code. The formatter was written by a
  local model (aifold-coder-python).

## 0.15.11 (2026-12-31)
- Agent jobs read files in smaller chunks, grep reports how many matches it found, the token cap counts only new
  tokens, and citations pick the one file that matches.

## 0.15.10 (2026-12-31)
- The version number for the reviewcheck release (0.15.9 was tagged without it).

## 0.15.9 (2026-12-31)
- Reviewers' findings must quote the code they are about (reviewcheck); findings without a real quote are sent back.

## 0.15.8 (2026-12-30)
- Agent jobs take a record kind (find, bug, log); settings an agent job doesn't know are refused with the reason.

## 0.15.1 to 0.15.7 (2026-12-30)
- Citation checks for the helpers' records: a find must cite file and line with a quote from the file, is asked
  once for missing citations (with an example from the file it read), and a retry that drops a cited item is
  refused. File names with spaces work.
- Agent jobs ask Ollama for the context size they need.
- Project names with spaces; jobs with several output files keep their file names.

## 0.15.0 (2026-12-30)
- Agent jobs: a local model works on a project read-only, on the machine that holds the project, optionally
  checked by a second model (a review pair).
- AIStation's own runner (the agent loop) with its tools, the diff check and best-of-N attempts.
- Kiosk session; attachments for jobs; the daily screenshot cull (rule C13); Settings > Work files in RAM.

## 0.14.0 to 0.14.2 (2026-12-29)
- Every model on the LAN, usable from every machine through the signed daemons; an OpenCode provider that finds
  them.
- Story jobs: write, draft and review, each machine with its own story model.
- Transcribe job; AIStation's jobs as MCP tools and skills; workers per machine role; measured VRAM limits.

## 0.13.0 to 0.13.8 (2026-12-29)
- The first public version, with the image job (Z-Image-Turbo on stable-diffusion.cpp).
- The hub finds the LAN's machines by itself (`--add` for one it can't), retries failed fetches, and pings awake
  machines after fetching a release. The app offers a restart after an update.
- Profiles: Who? > Add a person.
- The working-mode card when someone comes back during work: who the work is for, time left, and stop all work.
  `--work` shows what it waits for.
- Job ETAs from the first progress line.
- Fixes: the Settings tab's refresh error, a clearer message when Ollama is down.
