---
name: aistation-story
description: "Use when the user wants a story written, a story planned (premise, characters, outline), or a story text reviewed by an editor. Uses this LAN's story machine (AIStation jobs story-writer, story-draft, story-review)."
---

# Stories, written by AIStation's story machine

Pick the job:
- `story-writer`: the whole story. `{"prompt": "what to write: who, where, the turn, the tone", "words": 1500}`.
- `story-draft`: a plan first: premise, characters, a scene-by-scene outline and an opening scene. Same params.
  Prefer it for anything long: the user can change the plan before the story is written.
- `story-review`: an editor's notes on a text. `{"inputs": {"text": "chapters/ch1.md"}, "params": {"prompt":
  "what to look at (optional)", "words": 600}}`. The text must be a file in this project.

1. Call `aistation_job_types`; if the job can't run now, tell the user why (word for word) and stop.
2. Call `aistation_ask_job`. Words 100-8000. A story takes minutes (the model thinks first).
3. Done: read the saved .md file and give the user its path and a two-line summary; never claim it says more than
   it does. Not done: the reason.
