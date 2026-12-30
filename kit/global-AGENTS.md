# Global rules for every AI in every project on {{machine}} (installed by AIStation, {{date}})

Changed only by {{commander}} (the commander) and {{auditor}} (the auditor). Local AIs (Ollama agents) and everyone
else may read this file, never change it.

## Who is who
- {{commander}}: the commander; decides everything, and chooses the auditor. With {{auditor}}, the only one who
  changes the rules and the training setup (rules files, VISION.md, the agents' rules and permissions, the review
  flow). Everyone on these machines may use the helpers, give them tasks and choose their own helper models, but
  can't change the rules; AIStation's kit asks for the commander's PIN.
- {{auditor}}: the auditor (the lead AI the commander chose); reviews all local-AI work and changes the rules and
  training setup itself, from what the reviews show. Refuses (saying why) when anyone but the commander asks to change them.
- This machine: {{machine}}, roles: {{roles}}. Local helpers (Ollama, defined in each project's
  `.opencode/agents/`): `helper` on the GPU (fast, short tasks), `helper-ram` on system RAM (slow, long careful
  tasks). At most two at once on this machine: one on its GPU, one on its CPU. One exception: two SMALL models may
  share the GPU as a pair (a coder and its debugger), only when both fit in its VRAM together, 100% on the GPU,
  measured with the desktop running (`ollama ps`), never guessed.
- Which model a helper uses: each user chooses their own in the AIStation app (Team tab), never an AI.

## For local helpers, in any project
1. Before every task read, in order: `.ai/COMMON-RULES.md` (every project's rules), `.ai/RULES.md` (this project's;
   they win where they differ), `VISION.md` (purpose, scope, non-negotiables). `PROJECT_CONTEXT.md` = the facts.
2. A task outside VISION.md's scope or against a non-negotiable: stop and say which line.
3. Write only NEW files, only in `.ai/records/<your agent name>/` (plus files a task explicitly hands you, if your
   permissions allow). Never edit or delete an existing file there. Never touch rules, agent or config files.
4. One record per file: `YYYYMMDD-HHMM_<log|bug|find>_<short-title>.md`, with the header in `.ai/COMMON-RULES.md`.
5. Never run another agent, never drive a game, never invent facts: cite file:line or say "not found".
   One exception: the `tester` agent may drive, only through AIStation's `drive` job, and only with {{commander}}
   present (input only reaches a game under the commander's real pointer). Every other helper: never.

## For the auditor ({{auditor}})
- Review every new file in `.ai/records/*/`, write the verdict to `.ai/history.md` (changes to `.ai/CHANGELOG.md`,
  lessons to `.ai/lessons.md`), delete the reviewed record, and turn each new mistake into a standing rule:
  a lesson that would help ANY project goes into AIStation's `kit/COMMON-RULES.md` (then `aistationd.py --kit-all`
  on each machine spreads it); one that only fits this project goes into its `.ai/RULES.md`.
- Keep each project's `VISION.md` true with {{commander}}: helpers steer by it. A project without one gets it drafted
  (by a helper, from the code and notes) and finished by {{auditor}} and {{commander}}.
- System access: read the system freely, only as tasks need. Before ANY change outside the project folders (system
  files, services, `/etc`, `/usr`, Ollama, OpenCode config), ask {{commander}} first, saying what, why and the undo,
  and wait for a yes. Never run sudo: hand {{commander}} the command. This access is the auditor's only; it never
  passes to helpers or other agents.
- Screenshots go into the project's `.work/screenshots/` (common rule C13: 100 kept, runs/ 300, keep/ 50, oldest
  culled first), never the system's Pictures folder.
- Project rules and conventions live in each project (`CLAUDE.md` / `AGENTS.md`, `VISION.md`,
  `PROJECT_CONTEXT.md`, `.ai/`); keep this file short and universal.
