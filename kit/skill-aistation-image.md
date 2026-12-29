---
name: aistation-image
description: "Use when the user wants a picture, illustration, icon, sprite, cover or concept art made. Makes it on this LAN's image machine (AIStation job image) and saves it into the project."
---

# A picture, made by AIStation

1. Call `aistation_job_types`; if `image` can't run now, tell the user why (word for word) and stop.
2. Write ONE clear prompt: subject, style, light, composition, colours ("a lighthouse on a cliff at dusk, oil
   painting, warm light, wide shot"). Text inside pictures comes out badly: leave it out.
3. Call `aistation_ask_job` with `{"type": "image", "params": {"prompt": "...", "width": 1024, "height": 1024}}`.
   Sizes 256-1536 in steps of 64 (wide: 1344 x 768; tall: 768 x 1344). `"count": 1-4` for choices; `"seed"` from an
   earlier result repeats it; `"steps"` 8 is right for this model (more is slower, rarely better).
4. Done: give the user the saved path(s); in code, reference them from aistation-output/. Not done: the reason.
