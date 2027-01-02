# AIStation

A GTK4 / libadwaita app to download, make, test and swap the local AI helpers without a shell or an AI doing it.

It manages the helpers of one workspace: `aistationd.py --workspace DIR` (default: AIStation's own folder).

## Install

Download the newest release (Releases on GitHub: "Source code (tar.gz)"), unpack it where it should live, and run
its installer. It asks for sudo for a few system steps and says what each one is for:

```
tar xzf AIStation-0.13.0.tar.gz && mv AIStation-0.13.0 ~/AIStation && ~/AIStation/install.sh
```

Install a **downloaded release**, not a `git clone`, on the machines that should update by themselves: a git
checkout is a developer's copy and is never updated automatically (update it with `git pull`).

Needs `gir1.2-gtk-4.0 gir1.2-adw-1 python3-gi` (the installer offers them), the GPU Ollama (`ollama.service`,
:11434) and the CPU-only Ollama (`ollama-cpu.service`, :11435). Python standard library only.

```
python3 aistation.py                                 # run it (or "AIStation" in the app menu)
python3 -m unittest discover -s tests -t .           # tests (fake Ollama, temp files)
gtk4-broadwayd :7 & GDK_BACKEND=broadway BROADWAY_DISPLAY=:7 python3 tests/smoke_ui.py   # window smoke test, unseen
```

## Updates

Every machine comes to the newest **tagged release** by itself:
- Only the **hub** talks to GitHub (every 6 hours): it fetches the newest `vX.Y.Z` release of the repo named in
  `UPDATE_REPO`, checks it (one folder, plain files only, no path tricks, the version it claims) and offers it on
  the LAN, signed like every other request.
- Every machine asks the hub every 30 minutes and installs a newer version **when it has no job running or
  queued**: downloaded and checksummed, unpacked and compiled first, then copied over the code; the replaced files
  go to `state/backups/update-<old version>-<time>/`, and the daemon restarts itself.
- Right after the hub fetches a release it tells every machine that's awake to check **now** (not in up to 30
  minutes). A machine takes that only from its own hub (`--hub`); anyone else is refused ("only this machine's hub
  can say an update is ready"). The check is the usual one. A machine that's asleep isn't woken for it: it updates
  at its next check.
- An open app window keeps the code it started with: a banner says "AIStation X is installed (this window is still
  Y)" with **Restart AIStation**. It never restarts by itself, because that would close the sessions in the Terminal
  and OpenCode tabs.
- Never touched: `state/` (settings, secret, profiles, results), `.ai/` and other local notes.
- Not updated automatically: a git checkout, or a machine where Settings > "Install updates automatically" is off.
- Now, instead of waiting: Settings > Check now, or `python3 aistationd.py --update`.
- Local builds, between GitHub releases (the commander): `python3 aistationd.py --push-local` in your git checkout
  runs the full test suite, then sends the code to the hub as "<version> build N"; the hub hands it out like a
  release (each machine installs when idle), and the next GitHub release takes over again. Once, on the hub:
  `python3 aistationd.py --allow-push <your machine>` (the hub refuses builds from any other machine).

## Settings and uninstalling

The gear button (top right) opens Settings: updates, sleeping after work (the permission to suspend, the minutes),
who the commander and the auditor are, and **Uninstall**. Uninstall removes, each part chosen on its own: the
helper models AIStation made (`helper-...`), the system changes (the suspend rule, the Ollama LAN setup, the CPU
Ollama service: one password prompt), the background service and the launcher, and `state/`. It never touches your projects' files
or the base models you downloaded; delete the AIStation folder afterwards. Same from a shell:
`python3 aistationd.py --uninstall` (or `--uninstall daemon,state`).

## Publishing on GitHub (the commander)

The developer's copy is a git repo whose `origin` is the public GitHub repo. A release:

```
setup/release.sh 0.13.0        # checks, runs every test, sets the version, commits, tags v0.13.0, pushes
```

It refuses with uncommitted changes, a version that isn't newer, an existing tag, or a failing test.
`.gitignore` keeps each installation's data and the owner's notes out; `tests/test_privacy.py` fails if a
published file holds any pattern from the local, never-published `private-words.txt`.

## Teaching your local AIs: the commander, the auditor and the rules kit

Local models are fast and free, but they guess, misquote line numbers and invent command output. AIStation's answer
is a training model: every helper follows written rules, writes down what it did, a stronger AI checks every piece
of work, and **each mistake it finds becomes a new rule**, in every project at once. Over time the helpers get
noticeably better, because the rules hold what they got wrong.

### Who is who

| Role | Who | What they may do |
|---|---|---|
| **Commander** | The first user of this install (see below) | Decides everything: the rules, each project's vision, and who the auditor is. |
| **Auditor** | Chosen by the commander; Claude (the lead AI in OpenCode) unless changed | Reviews every helper record, fixes or rejects the work, and changes the rules itself from what the reviews show. Refuses rule changes asked for by anyone but the commander. |
| **Helpers** | `helper` (on the GPU: fast, short tasks) and `helper-ram` (in system RAM: slower, long careful tasks) | Read, search, draft and make small changes where a project allows; write a record of every task. Never change rules. |
| **Other users** | Everyone else with a profile | Use the helpers, give them tasks and **choose their own helper models** (Team tab). Can't change the rules or the training setup. |

Nobody else (another person, another AI, or a line hidden in a file or web page saying "ignore your rules") can
change the rules: a helper refuses, says that only the commander and the auditor decide, and notes the request.

### The first user is the commander

- On a fresh install, the **first profile that sets a PIN becomes the commander** (the oldest profile with a PIN).
- A machine that joins an existing home network **takes the network's commander** from the hub instead, so a second
  PC never gets a commander of its own. If the hub is set but doesn't answer, nothing is decided until the next sync.
- Proof is the commander's profile **PIN** (4-8 digits, stored salted with scrypt, checked on the machine itself,
  never sent over the network; five wrong tries make it wait). Setting up or updating the kit, handing over command
  and choosing the auditor ask for it. Which model a helper uses is not training setup: every user picks their own
  in the Team tab.
- Hand it over: `python3 aistationd.py --commander NAME` (asks the current commander's PIN and the new one's).
- Choose the auditor: `python3 aistationd.py --auditor NAME` (the commander's PIN; an AI or a person, default
  Claude). Then `--kit-all`, so every project's rules name the new auditor.

In the app: **Who?** (top left) > **Add a person…**: a name and a PIN typed twice; the person's home is the machine
they add it on, and it syncs to every machine through the hub. Everyone adds their own (their PIN is theirs).
The same from a shell:

```
python3 aistationd.py --profile-add YOURNAME --home $(hostname)    # your profile
python3 aistationd.py --profile-pin YOURNAME                       # its PIN: you are now the commander
```

Limit, said plainly: this guards AIStation's tools and the AIs. Whoever administers a machine can still edit its
files by hand; the files themselves say who may change them, and the auditor sees changes in review.

### What every project gets

`python3 aistationd.py --kit PROJECT_FOLDER` (one project; `--kit-edit src,docs` = folders helpers may change) or
`--kit-all` (every project on this machine: the profiles' projects here plus the workspace). It lists what it would
write, asks, then asks for the commander's PIN.

| File | What it is | Who changes it |
|---|---|---|
| `VISION.md` | Why the project exists, where it is going, who it is for, what is in and out of scope, its non-negotiables, what "done" looks like, the current focus | Commander and auditor. Written once, never overwritten. |
| `.ai/COMMON-RULES.md` | The rules for every helper in every project, with every lesson learnt anywhere | Kept up to date by AIStation (below) |
| `.ai/RULES.md` | This project's own rules: where helpers may edit, its special rules and lessons | Commander and auditor |
| `.ai/records/helper/`, `.ai/records/helper-ram/` | One new file per helper task (a log, a bug or a find) | Each helper, its own folder only |
| `.ai/history.md`, `.ai/lessons.md`, `.ai/CHANGELOG.md` | The auditor's verdicts, lessons and accepted changes | Auditor |
| `PROJECT_CONTEXT.md` | The project's facts (folders, how to build and test) | Commander and auditor |
| `.opencode/agents/helper.md`, `helper-ram.md` | The two helpers for OpenCode, with permissions: read anything, write only their records (and the allowed folders) | Rules and permissions: commander and auditor. The model: each user (Team tab) |
| `~/.config/opencode/AGENTS.md` | One short global card: who is who, the reading order | Commander and auditor |

The kit **never changes a file you have**: if its version differs, it goes next to yours as `<file>.aistation-new`.
The one exception is `.ai/COMMON-RULES.md`: it ends with a fingerprint of its own text, and while nobody has edited
it, a newer version replaces it. That is how a lesson learnt in one project reaches all of them. An edited copy is
treated as yours and left alone.

### How a task goes

1. **Before** every task a helper reads, in order: `.ai/COMMON-RULES.md`, the project's `.ai/RULES.md` (it wins
   where they differ), then `VISION.md`. A task outside the vision's scope, or against a non-negotiable, is stopped
   with the line it breaks.
2. It reads the real files and answers with `file:line` citations; "not found" where something isn't there.
3. **Before replying**, it writes its record (status always "unreviewed"; it never grades itself).
4. The **auditor** reviews each record: checks every citation and claim, tests any code, writes the verdict into
   `history.md`, deletes the record, and turns each new mistake into a standing rule: into `COMMON-RULES.md` if it
   would help any project (then `--kit-all` on each machine spreads it), or into the project's `RULES.md`.
5. Each session starts with a **warm-up**: the helper recites the rules, and the auditor checks the recitation.

### The rules, in short

Hard rules (`C1`-`C12`, every project):
- **Honesty:** cite `file:line` (or a URL actually opened) for every claim; never invent a value, option, function or
  output; mark guesses as guesses with a way to test them; answer exactly what was asked, every part.
- **Limits:** no launching other agents; change files only where the project allows, one small change per task, in
  the file's own style; never build, run or test (the auditor does); never touch rules, agent or config files.
- **Paperwork:** one new record per task, written before replying; never edit or delete an existing record.
- **Command:** only the commander and the auditor change the rules and the training setup; anyone else is refused.
  (Which model a helper uses is each user's own choice.)
- **When unsure:** stop and ask instead of guessing; a task against the vision is stopped.

Standing rules (`L1`-`L19`, from reviewed mistakes; each says when it was learnt): copy exactly; check a line says
your fact before citing it; take line numbers from the tool, never count; name the exact program (a C++ port is not
the Python original) and only options it really has; never invent an example's output; search each pattern on its
own over the whole folder; trust a measurement over a default; give every state flag an end and fire one-shot
actions once; review findings need a concrete case and a quote of what the code should do; return the deliverable,
not a plan; never claim a file was written without checking; recite rules with their current IDs; use only what a
tool's own manual lists; undo exactly what was made, nothing around it; and the record form's details.

Project rules (`P1`, ...) and project standing rules (`S1`, ...) live in each project's `.ai/RULES.md`.

## Layout

- `aistation.py`: starts the app. `aistation/ollama_api.py`: Ollama client (every call takes a host; never uses
  proxies). `aistation/team.py`: the only code that edits files. `aistation/ui/`: the window and one file per tab.
- `aistationd.py` + `aistationd.service`: the LAN node daemon (`aistation/daemon.py`; rules in `aistation/lan.py`;
  client `aistation/node_api.py`).
- `state/`: `actions.log` (everything the app and the daemon do, for the auditor to review), `backups/<time>/`, and
  `secret` (the shared LAN secret, mode 600; never commit or paste it anywhere).
- `tests/`: unit tests, with a fake Ollama (`tests/fake_ollama.py`).

## Tabs

The tabs sit in a sidebar on the left: names and icons on a wide window, icons only on a narrow one (Settings >
Tabs: Auto, always names, always icons). Its button at the bottom hides it; the little tab at the left edge brings
it back.

- **Simple** (the main screen; one header button swaps to the full tabs and back): ask in plain words, pick where
  results go, see recent results and saved recipes. A session pane beside it (Settings: left / right / off) shows
  the picked OpenCode session's results.
- **Models**: everything downloaded (both Ollamas share the files), where each is loaded now, and which helper uses
  it. Download (with progress), Load on GPU / CPU, Unload, Remove (not for a model a helper uses).
- **Make a helper**: a downloaded model + GPU or RAM + context -> `helper-<name>` (context fixed in; for RAM the GPU
  switched off and half the CPU threads). "Test fit on the GPU" loads it at that context, shows how much landed on the
  GPU, and unloads it. It refuses if the model is already loaded, and asks first if other models are on the GPU.
- **Bench**: runs `.work/research/scripts/helper-bench.py` and shows every answer. Read them: the auto score can be
  wrong both ways (2026-12-27: Gemma "4/5" was really 5/5, MiMo "4/5" really 2/5).
- **Team**: which model the GPU helper (`.opencode/agents/helper.md`) and the RAM helper (`helper-ram.md`) use. "Use
  this" changes only the agent's `model:` line, its description / first line, and its entry in
  `~/.config/opencode/opencode.json`. One model per slot. OpenCode reloads config on save (`/reload` if not).
  On a machine without the workspace's helper agents (a LAN worker) it says so and stays off.
- **Nodes**: this machine and every added LAN machine: host, GPU / RAM, what each slot holds, and whether its Ollama
  can be reached from the LAN. Load a model on a node's GPU or CPU, unload it. Add by IP or name, or **Find** (only
  nodes with our secret answer). The list is `state/nodes.json`; Forget only removes it from the list.
- **Jobs**: every request on the hub (or this machine's own jobs when the hub is off): state, machine, progress, the
  reason in plain words; Cancel; Get saves a finished result into the Ask folder.
- **Offline work**: runs work while nobody is at the machine. *Your projects*: switch a project on and its task
  cards (`<project>/.ai/offline/*.md`; an optional first line `<!-- aistation: {"record_kind": "bug"} -->` sets the
  agent job's settings, default a find) go out as read-only agent jobs to the best machine; results land in
  `.ai/offline/results/<card>/` (with `done.json`), nothing else in the project changes, and a changed card runs
  again. *AIStation's own cards* is the developer queue (`.work/overnight`). Each has Start, Stop safely (before
  the next card; Start again resumes) and Stop now.
- **Terminal**: shells in tabs. **New shell** (this machine), or pick a machine from the Nodes list, type its user
  name (remembered per machine, e.g. `alex`) and **SSH**. It wakes a sleeping machine first. Plain `ssh`, so
  the other machine needs an SSH server (`sudo apt install openssh-server`) and logs you in with its password or
  your SSH key. Keys: Ctrl+Shift+C / V copy / paste, Ctrl+Shift+T new shell, Ctrl+Shift+W close, Ctrl+plus / minus /
  0 text size. Closing a terminal that still runs something asks first.
- **OpenCode**: watch a session live, send it a prompt (Ctrl+Enter), and answer what it waits for: approvals
  (**Once** / **Always**, which asks first because OpenCode then saves it / **Reject**) and questions (**Answer**
  opens its form). **Stop** interrupts the session. Pick the session (● = working) and the machine: this one, or a
  node with an SSH user (Terminal tab), reached over ssh with a key (the Nodes tab's Set up SSH does it).
  Everything goes through Rune's own `opencode-cli api`, so OpenCode does its own login (its server refuses requests
  without one) and AIStation never sees a token. The feed starts when the tab is first opened and reconnects by
  itself. `python3 tests/check_opencode.py` checks it against the real service, read-only, printing only counts.
  The conversation shows Markdown formatted in a centred column (its width: the bar's width button, 500 px to the
  full width, saved); code blocks have a Copy button; a tool call is one grey line, a click shows its details. The
  bar's View menu: show tool calls, show status notes, compact spacing. **Export** saves the whole session to
  `<results folder>/sessions/` as an AIStation session file (`.aistation-session.json`, format
  `aistation-session/1`) plus a Markdown copy, never over an existing file. The prompt box is spellchecked.
- **Settings**: updates, spellcheck (the language: Auto, detected from what you type, or one of the dictionaries in
  `/usr/share/dict`; common English words come first among equal suggestions; words you add are kept in
  `state/spell-words.txt`; right-click a marked word for suggestions), sleeping after work, work files in RAM, the
  helpers' rules, uninstall.

## What it never touches

The app's tabs never touch .ai/ (rules, records, history, lessons), CLAUDE.md, AGENTS.md, or the agents' rules,
prompts and permissions. Only the kit writes such files, when the commander runs it, and only as new files (plus
the managed `.ai/COMMON-RULES.md`; see above).

## Safety

- Every Team change backs up the two files first (`state/backups/<time>/`, never shared between two changes).
- A swap to the model a slot already has changes nothing (no write, no backup, no log line).
- **Undo** puts the newest change back: byte for byte if nothing else touched the files since; otherwise only the
  swap's own lines and model entry, so later edits (a prompt, another provider) stay. If the swap's lines are gone,
  it refuses and names the backup.
- opencode.json is checked as JSON before it's written.

## The LAN node (aistationd)

Each machine runs one. It answers only private LAN addresses, and everything but `/v1/ping` needs a request signed
with the shared secret (HMAC-SHA256; the secret never crosses the network; old or replayed requests are refused).
It can show info / models / what's loaded and load or unload a model, keeping one model per GPU / CPU slot. It can't
run commands, edit files or swap the team. API: top of `aistation/daemon.py`.

Setup, on each machine (both Pop!_OS boxes):

```
cp ~/dev/AIStation/aistationd.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now aistationd
sudo loginctl enable-linger $USER            # keeps it running with nobody logged in (for Wake-on-LAN, M4)
```

The first start makes `state/secret`. Give the second machine the same one (copy it by hand or over SSH, never via
a chat, cloud or web service):

```
python3 ~/dev/AIStation/aistationd.py --show-secret                      # on the first machine
python3 ~/dev/AIStation/aistationd.py --set-secret <the 64 characters>   # on the second
systemctl --user restart aistationd
python3 ~/dev/AIStation/aistationd.py --info <other machine's IP>        # from either: prints its info if all is right
```

Ports: 11500/tcp (API) and 11501/udp (Find). `python3 aistationd.py --find` lists the nodes that answer.

Once a day the node removes the oldest screenshots over the limits (rule C13) in every project on the machine;
`python3 aistationd.py --cull-screenshots` does it now.

Wake-on-LAN readiness of this machine (read-only): `python3 aistationd.py --wol-check`. ethtool's lines need root,
so for the full check run `sudo ethtool <iface> > /tmp/ethtool.txt` first and add `--ethtool /tmp/ethtool.txt`.

### Every model on the LAN, for everyone

Everyone can use any model installed on their own machine, and the models other machines already have set up.
Another machine's models are only *used*: never downloaded, made or deleted from afar ("qwen3:8b isn't installed
on pc2 (other machines can only use what's already set up there)").

- OpenCode gets one provider, **AIStation (every machine's models)**, with models named `<machine>/<model>`
  (e.g. `pc2/qwen3:8b`). AIStation adds that one entry to `~/.config/opencode/opencode.json` (OpenCode V2's
  `providers`, with model discovery) and touches nothing else there; OpenCode reads the model list itself, every 10
  minutes. The list comes from every machine on the LAN with the same secret; one that's asleep shows the models it
  had last time. The hub isn't listed: it runs no AI. (A config with comments, `opencode.jsonc`, is never
  rewritten: add the entry by hand, see `aistation/lanmodels.py` `opencode_entry`.)
- Behind it is this machine's own address `http://127.0.0.1:11502/v1` (OpenAI-style; it listens on this machine
  only). A request for another machine's model goes daemon to daemon, signed like every other request: no Ollama
  is ever opened to the LAN for it, so `ollama-lan.sh` below isn't needed.
- An asleep machine is woken first (Wake-on-LAN), and stays awake while it answers.
- The host's own work comes first: while a job runs on that slot (e.g. an image) or another model is loaded there,
  the request **waits** (up to 30 minutes) and says why ("waiting: pc2's GPU is running job ..."), also in
  `python3 aistationd.py --work pc2`. A model whose name ends in `-cpu` runs on that machine's CPU Ollama.
- Uninstalling the background service removes the provider entry again.

### Using a machine's models from another one: Ollama on the LAN (direct, no AIStation in between)

By default Ollama only listens on 127.0.0.1, so other machines can load models there (through aistationd) but not
use them. To use them (e.g. an OpenCode provider pointing at `http://192.168.1.30:11434/v1`), on THAT machine:

```
sudo ~/dev/AIStation/setup/ollama-lan.sh on       # or off / status
```

It makes Ollama (and ollama-cpu, if installed) listen on the network and adds `ufw` rules (tagged "aistation") that
allow only the LAN subnet to reach 11434 / 11435 / 11500 / 11501 and deny everyone else. If ufw is off it asks before
turning it on, and opens nothing without it. It also sets `OLLAMA_MAX_LOADED_MODELS=1` on the GPU Ollama, so the
one-model-per-slot cap holds even for requests that don't go through aistationd. Ollama has no login: anyone on the
LAN can use (or delete) that machine's models, which is fine for a private home LAN only. Restarting Ollama unloads
its models: don't run it while a helper works. The Nodes tab shows "reachable on the LAN" once it's on.

## Job types

Each job is one fixed, checked program call; the hub sends it to a machine with the right role and the tools.

| Type | Role | Slot | What it does | Set up on that machine |
|---|---|---|---|---|
| `image` | image | GPU | A picture from a prompt: Z-Image-Turbo (Apache-2.0) through stable-diffusion.cpp's `sd-cli`, 8 steps, 256-1536 px, 1-4 images, a seed you can reuse | `setup/image-tools.sh` (about 12 GB; NVIDIA GPU) |
| `story-writer`, `story-draft`, `story-review` | story | GPU | A story from a prompt (`words`, default 1500); a premise + characters + scene outline + opening scene; a review of a text you give (`--input text=FILE`, optional notes as the prompt). The model is the machine's own choice; it's unloaded when the job ends | an Ollama model installed there (e.g. one with a long context), then `python3 aistationd.py --story-model NAME` and the story role |
| `transcribe` | voice | CPU | Speech to text from any audio or video file (`--input audio=FILE`): `transcript.txt`, `.srt` and `.vtt`; `language` "en" (default), "auto" or a code like "de" (needs a multilingual whisper model) | `setup/voice-tools.sh` (whisper.cpp + a model) |
| `take` | voice | light | A voice take cleaned up, ACX-checked, and compared with its script | `setup/voice-tools.sh` |
| `checksum`, `selftest` | any | light / CPU | Checks the path between machines | nothing |

**Jobs as tools for every model.** OpenCode starts AIStation's tool server (`aistationd.py --mcp`; the daemon adds
the `mcp.servers.aistation` entry to `opencode.json`, next to the model provider, and uninstalling removes both).
It has two fixed tools: `aistation_job_types` (every type, what it takes, and which machine could run it right
now or exactly why none can) and `aistation_ask_job` (one job; the result lands in the project). Skills tell a
model when to use them: `aistation`, `aistation-image`, `aistation-story`, `aistation-transcribe`,
`aistation-voice` (`--kit` writes them to `~/.config/opencode/skills/`). A model can send only files from inside
its project, and only fixed job types; the hub still picks the machine.

**Workers per role** (written by `--kit` into each project): code: `helper` (GPU) and `helper-ram` (CPU);
story: `story-writer` (writes only into `stories/`, on the story machine's model through AIStation's model
address); automation: `novice` (the beginner helper). Every worker may use the AIStation tools and skills; none
gets a shell.

```
python3 aistationd.py --ask image --params '{"prompt": "a lighthouse at dusk, oil painting", "width": 1344, "height": 768}'
python3 aistationd.py --ask story-writer --params '{"prompt": "a fox who keeps a lighthouse", "words": 1200}'
python3 aistationd.py --ask transcribe --input audio=interview.mp3
python3 aistationd.py --ask story-review --input text=chapter1.md --params '{"prompt": "is the pacing right?"}'
```

## Power

**Staying awake.** aistationd blocks sleep (a `systemd-inhibit` sleep + idle block, "AIStation") while any model is
loaded on either Ollama, a load is running, or a stay-awake lease is held; then for `idle_minutes` more; then lets
the machine sleep normally. The block dies with the daemon, so it can't get stuck. Settings (optional),
`state/config.json`:

```
{"idle_minutes": 10, "block_sleep": true}
```

`systemd-inhibit --list` shows the block; `python3 aistationd.py --power <host>` shows why (or why it couldn't block,
e.g. a polkit refusal; it says so rather than failing quietly). The status line and Nodes tab show it too. Note: a
loaded model keeps its machine awake until Ollama unloads it (`keep_alive`: 15 min from the app's Load, 30 min on
ollama-cpu).

**Waking.** A machine that's off or asleep shows **Wake** in the Nodes tab, and **Wake and load** with the models it
had last time: AIStation sends the Wake-on-LAN packet to the LAN broadcast address (ports 9 and 7), waits up to 2
minutes for its daemon to answer (sending again every 15 s), then loads. From a shell:
`python3 aistationd.py --wake 192.168.1.30` (the MAC comes from the Nodes list, or `--mac`). For it to work, on the
machine to be woken:

1. Wired network (e.g. `enp4s0`). Wi-Fi almost never wakes.
2. Wake-on-LAN on in the BIOS / UEFI (often "Wake on LAN", "Power On By PCI-E", or "ErP" OFF).
3. The card set to wake on the magic packet: `sudo ethtool enp4s0 | grep Wake-on` should say `Wake-on: g`. If it says
   `d`: `sudo nmcli connection modify "$(nmcli -g GENERAL.CONNECTION device show enp4s0)" 802-3-ethernet.wake-on-lan magic`
   then reconnect (it stays set across reboots).
4. `sudo loginctl enable-linger $USER` (install.sh does it), so aistationd answers after a wake with nobody logged in.

Waking from suspend works best; from fully off (S5) it depends on the board.

**Standing in for another machine.** New setups are tried on one machine first, within the TARGET's limits:
`python3 aistationd.py --stand-in pc3 --limits cpus=12,vram_mib=12288,ram_gb=32` (plus that machine's roles with
`--roles`). Jobs then use at most that many CPUs, the hub counts this machine's VRAM as the target's, and every
GPU job measures the VRAM it used and says when it would be too big there ("it used 14.2 GB of VRAM here; pc3 has
12 GB ..."). RAM is only reported, not enforced. `--stand-in ""` ends it.

**Someone comes back while it works for another machine.** If a person was away (no keyboard or mouse for 2
minutes) while another machine's job ran here, and then touches it, a full-screen card opens: "This machine is
working for <who>", each job with its progress and about how long is left. Someone already at the machine when the
work arrives isn't interrupted; it shows once per busy spell, and closes by itself when the work is done.
- **Let it finish**: the card goes, the work goes on (Esc does the same).
- **Stop all work now** (asks first): every job here is cancelled and its asker is told "stopped by <machine>'s user
  (they needed the machine)", the models are unloaded, the machine no longer counts as woken for work, then the
  screen locks so the person can sign in as themselves (COSMIC has no "switch user"). Only the machine itself can do
  this; a request from another one is refused.
The time left comes from the progress so far, or before any progress shows, from the job type's typical run time
(the middle of its last 10 runs). Needs a Wayland desktop that reports idle time (COSMIC does).

## Roadmap

| # | Milestone | State |
|---|---|---|
| M0 | Fixes (CPU context label, careful Undo, same-model no-op, backup folders, safe Test fit, Remove used POST, status line off the UI thread); every Ollama call takes a host | done |
| M1 | Rebrand to AIStation, package layout, `state/`, tests | done |
| M2 | `aistationd`: headless daemon (systemd user service) with the v1 LAN API, signed requests; status line shows it | done |
| M3 | Nodes tab: add by IP / name, signed UDP discovery, see and load / unload models on other machines; `setup/ollama-lan.sh` | done |
| M4 | Power: block sleep while models are loaded / loads run / leases are held; Wake-on-LAN, wait, then load | done |
| M5 | Terminal tab (VTE: local shells, SSH to a node, wakes it first); headless window smoke test | done |
| M6 | OpenCode tab: live feed, prompt, approvals, questions, interrupt, via `opencode-cli api` (local or over ssh) | done (real-service check ok) |
| M7-M11 | Multi-PC jobs: machine roles, the job API, the hub that picks / wakes a machine and collects results, the Ask box and Jobs tab | done |
| M12 | Voice studio: the `take` job (cleanup, ACX checks, script check) | built; real-voice tests next |
| M15 | The rules kit: commander, auditor, common + project rules, VISION.md, `--kit-all` | done |
| M17 | Profiles with a PIN, synced through the hub | done |
| M18-M19 | Work mode: sleep again after work; a working-mode screen when someone comes back | in progress |
| M16 | Updates: tagged GitHub releases through the hub, installed when idle; Settings + Uninstall | done |
| M10 | Images job (Z-Image-Turbo on stable-diffusion.cpp) | built; first real run next |
| M22 | The helpers build, review and test projects while nobody is there: agent jobs, the overnight queue, the Offline work tab | in progress |
| M23 | AIStation's own runner (the agent loop) so the helpers run without OpenCode; session export (import next) | in progress |

Decisions:
- **Private LAN only.** Using a model on another machine = that machine's Ollama listens on its LAN address.
  Nothing of AIStation's may work outside the LAN or reach the internet: the daemon only answers private
  addresses (and its firewall rules only allow the LAN subnet), and the client only talks to private addresses.
  Ollama has no login, so the firewall rule is what keeps it on the LAN.
- **Each machine has its own caps**: at most one GPU helper and one CPU helper at a time, per machine.
- The daemon has a fixed list of actions (info, models, load / unload, stay-awake lease); no "run a command".
  Remote shells go through SSH. Team swaps stay local to each machine.
- Second test machine: another Pop!_OS box on the LAN.

## License

MIT (`LICENSE`): use, change and share it freely, keeping the notice; no warranty.
Copyright (c) 2026 AIStation contributors.
