---
name: aistation
description: "Use when something should be MADE by another machine of this LAN: a picture, a story or story plan, a review of a text, a transcript of a recording, a cleaned voice take, or to test AIStation. AIStation sends the job to the best machine (it may wake it) and saves the result in this project's aistation-output/ folder."
---

# AIStation jobs (installed by AIStation on {{machine}})

AIStation runs fixed job types on the best machine of this LAN (each machine has roles: image, voice, story ...)
and saves the result into the current project. You never pick the machine; the hub does. Job types now:
{{types}}.

## With the tools (preferred)
1. Call `aistation_job_types`. It lists every job type, what it takes, and which machine could run it RIGHT NOW,
   or exactly why none can. If none can, tell the user that reason word for word and stop.
2. Call `aistation_ask_job` with `type`, `params` (the settings job_types lists) and, for a job that takes a file,
   `inputs` (`{"audio": "takes/take1.wav"}`: paths inside this project only). It waits until the job ends (a
   sleeping machine is woken first; a big job can take minutes).
3. It answers one JSON object: `{"state": "done" | "failed" | "lost" | "cancelled" | "refused", "reason": "...",
   "files": [paths], "notes": [...]}`.

## Without the tools (a shell)
```sh
python3 {{aistation_dir}}/aistationd.py --ask TYPE --params 'JSON' --to "$PWD" --json [--input KEY=FILE]
```
The LAST line of stdout is the same JSON object.

## After it ends
- done: tell the user the saved path(s) from "files" and use them (reference the image, read the transcript).
- anything else: tell the user the "reason" word for word (e.g. "pc2 didn't wake in 2 minutes", "no machine can
  do this now: ..."). Don't retry more than once.
- A "notes" line like "the hub doesn't answer: working without it" is worth passing on.
- Never edit AIStation's files or its state/ folder.

More detail for one kind of job: the skills `aistation-image`, `aistation-story`, `aistation-transcribe`,
`aistation-voice`.
