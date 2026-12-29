---
name: aistation-voice
description: "Use when the user records voice-acting or audiobook takes and wants one cleaned up and checked against ACX audiobook specs (loudness, peaks, noise floor), optionally against the script that was read. AIStation job take."
---

# A voice take, cleaned and checked by AIStation

1. The take must be a file in this project (wav is best). The raw take is never changed.
2. Call `aistation_job_types`; if `take` can't run now, tell the user why (word for word) and stop.
3. Call `aistation_ask_job` with `{"type": "take", "inputs": {"audio": "takes/ch1-take3.wav"}}`; add
   `"params": {"script": "the exact text that was read"}` to get missed / added / changed words listed.
4. Done: take-clean.wav (48 kHz mono, ACX loudness) and report.txt / report.json. Tell the user PASS or what failed,
   with the report's own numbers and tip. Not done: the reason.
