---
name: aistation
description: "Use when the user asks for a picture, image, video, clip, transcription or story draft to be made, or to test AIStation: AIStation sends the job to the best machine on this LAN (it may wake it) and saves the result in this project's aistation-output/ folder."
---

# AIStation jobs (installed by AIStation on {{machine}})

AIStation runs a job on the best machine on this LAN (each machine has roles: image, video, voice, story ...)
and saves the result into the current project. You never pick the machine; the hub does.

## Run it
```sh
python3 {{aistation_dir}}/aistationd.py --ask TYPE --params 'JSON' --to "$PWD" --json
```
- TYPE is one of the job types this AIStation knows: {{types}}.
- JSON holds the settings, e.g. `{"prompt": "a red fox in snow, pixel art"}`; for `selftest`:
  `{"seconds": 3, "text": "hello"}`.
- `--to` is the project folder (use the session's working directory). Results land in `<project>/aistation-output/`
  as `<type>-<date-time>.<ext>`; nothing is ever overwritten.
- It waits until the job ends (a sleeping machine is woken first; a big job can take minutes). Progress goes to
  stderr; the LAST line of stdout is one JSON object:
  `{"state": "done" | "failed" | "lost" | "cancelled" | "refused", "reason": "...", "files": [paths], "notes": [...]}`

## After it ends
- done: tell the user the saved path(s) from "files" and use them (e.g. reference the image in the code).
- anything else: tell the user the "reason" word for word (it says why, e.g. "pc2 didn't wake in 2 minutes",
  "sd-cli isn't installed on pc2", "no machine can do this now: ..."). Don't retry more than once.
- A "notes" line like "the hub doesn't answer: working without it" is worth passing on.
- Never edit AIStation's files or its state/ folder.
