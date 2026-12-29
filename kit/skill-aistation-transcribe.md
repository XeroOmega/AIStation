---
name: aistation-transcribe
description: "Use when the user wants a recording, interview, voice memo, podcast or video turned into text or subtitles (.txt, .srt, .vtt). Uses this LAN's voice machine (AIStation job transcribe)."
---

# Speech to text, by AIStation's voice machine

1. The recording must be a file in this project (any audio or video ffmpeg reads: wav, mp3, m4a, mp4 ...).
2. Call `aistation_job_types`; if `transcribe` can't run now, tell the user why (word for word) and stop.
3. Call `aistation_ask_job` with `{"type": "transcribe", "inputs": {"audio": "path/in/project.mp3"},
   "params": {"language": "en"}}`. `"auto"` lets it guess; another language (e.g. "de") needs a multilingual model
   on that machine (the reason says so if it hasn't one).
4. Done: three files (transcript.txt, .srt subtitles, .vtt for the web). Read the .txt before you quote it; speech
   recognition makes mistakes, so say it may contain some. Not done: the reason.
