#!/usr/bin/env python3
"""aistationd: this machine's AIStation node on the private LAN (see aistation/daemon.py).

  python3 aistationd.py                     run (port 11500, all interfaces; LAN addresses only are answered)
  python3 aistationd.py --show-secret       print the shared secret (made on first use, state/secret, mode 600)
  python3 aistationd.py --set-secret TEXT   use the same secret as the other nodes
  python3 aistationd.py --ping HOST         is HOST's daemon up?   --info HOST: its signed info (checks the secret)
  python3 aistationd.py --find              the nodes on the LAN that share our secret
"""
import argparse
import json
import pathlib
import signal
import socket
import subprocess
import sys
import threading
import time

from aistation import daemon, lan, nodes, ollama_api, power, roles, team, uploads
from aistation.node_api import NodeClient, NodeError


def push_local(port):
    """--push-local: tests, pack, send to the hub (2027-01-01)."""
    import subprocess
    import tempfile
    from aistation import __version__, update
    from aistation.request import hub_host
    root = pathlib.Path(__file__).resolve().parent
    if not (root / ".git").exists():
        print("only the commander's git checkout sends local builds (this is an installed copy)", file=sys.stderr)
        return 1
    host = hub_host()
    if not host:
        print("no hub set on this machine (Settings, or state/config.json \"hub\")", file=sys.stderr)
        return 1
    print("running the full test suite first ...", flush=True)
    r = subprocess.run([sys.executable, "-W", "error::ResourceWarning", "-m", "unittest", "discover", "-s", "tests",
                        "-t", "."], cwd=root, capture_output=True, text=True)
    tail = (r.stderr or "").strip().splitlines()[-3:]
    if r.returncode != 0:
        print("not sent: the tests fail:\n  " + "\n  ".join(tail), file=sys.stderr)
        return 1
    print("  " + " ".join(tail))
    c = NodeClient(host, port)
    try:
        have = c.update_info()
    except NodeError as e:
        print(f"the hub didn't answer ({e})", file=sys.stderr)
        return 1
    same = have and update.version_tuple(have.get("version")) == update.version_tuple(__version__)
    build = update.build_of(have) + 1 if same else 1
    with tempfile.TemporaryDirectory() as t:
        arch = pathlib.Path(t) / f"AIStation-v{__version__}-b{build}.tar.gz"
        try:
            names = update.pack_local(arch, root)
            o = c.update_push(arch, __version__, build)
        except (update.UpdateError, NodeError) as e:
            print(f"not sent: {e}", file=sys.stderr)
            return 1
    print(f"sent {len(names)} files: the hub now offers {update.label(o)}; awake machines were told to check "
          f"(each installs when idle)")
    return 0


def main():
    p = argparse.ArgumentParser(description="AIStation LAN node")
    p.add_argument("--bind", default="0.0.0.0")
    p.add_argument("--port", type=int, default=lan.PORT)
    p.add_argument("--show-secret", action="store_true")
    p.add_argument("--set-secret", metavar="TEXT")
    p.add_argument("--ping", metavar="HOST")
    p.add_argument("--info", metavar="HOST")
    p.add_argument("--uninstall", metavar="PARTS", nargs="?", const="models,system,daemon,state",
                   help="remove AIStation from this machine: models,system,daemon,state (default: all); asks first; "
                        "projects' files are never touched")
    p.add_argument("--update", action="store_true",
                   help="check for an AIStation update now (through the hub) and show the result")
    p.add_argument("--idle-watch", metavar="SECONDS", type=int, nargs="?", const=10,
                   help="test: show what the desktop says about keyboard use (idle after SECONDS, default 10), "
                        "and whether the after-work sleep would count this machine as in use; Ctrl+C ends it")
    p.add_argument("--mcp", action="store_true", help="AIStation's job tools for a model (MCP on stdio; OpenCode "
                                                         "starts this itself)")
    p.add_argument("--work", metavar="HOST", nargs="?", const="127.0.0.1",
                   help="what runs on a machine for others, and what its working-mode card is waiting for")
    p.add_argument("--find", action="store_true", help="list the AIStation nodes on the LAN that share our secret")
    p.add_argument("--add", metavar="HOST", help="add a machine to this one's list (e.g. on a hub without the app); "
                                                 "its name and MAC are asked from it")
    p.add_argument("--wake", metavar="HOST", help="wake HOST (MAC from the Nodes list, or --mac) and wait for it")
    p.add_argument("--mac")
    p.add_argument("--power", metavar="HOST", help="HOST's power state (is sleep blocked, and why)")
    p.add_argument("--no-power", action="store_true", help="run without blocking sleep")
    p.add_argument("--selftest", metavar="HOST", help="send a harmless test job to HOST's daemon, wait, and "
                                                      "download its result into ./aistation-output (checks M8)")
    p.add_argument("--ask", metavar="TYPE", help="ask for a job through the hub (or directly if it's off), e.g. "
                                                 "selftest; the result lands in --to/aistation-output")
    p.add_argument("--params", metavar="JSON", default="{}", help="settings for --ask, e.g. '{\"seconds\": 5}'")
    p.add_argument("--script", metavar="FILE", help="for --ask take: the text that was read (checks missed words)")
    p.add_argument("--input", metavar="KEY=FILE", action="append", default=[],
                   help="for --ask: a file the job takes, e.g. file=take1.wav (repeatable)")
    p.add_argument("--to", metavar="FOLDER", default=".", help="project folder for --ask results (default: here)")
    p.add_argument("--json", action="store_true", help="for --ask: print one JSON result line (for the OpenCode skill)")
    p.add_argument("--kit", metavar="PROJECT", help="set up the helper rules + teaching kit in a project folder "
                                                    "(shows what it writes and asks; never changes existing files)")
    p.add_argument("--commander", metavar="NAME",
                   help="the one profile that decides the helpers' rules + training setup (asks the PINs)")
    p.add_argument("--auditor", metavar="NAME",
                   help="the commander chooses who reviews the helpers and keeps their rules (default Claude)")
    p.add_argument("--kit-all", action="store_true",
                   help="set up / update the kit in EVERY project on this machine (profiles' projects + workspace)")
    p.add_argument("--kit-edit", metavar="DIRS", default="", help="for --kit: folders helpers may change, e.g. src,docs")
    p.add_argument("--kit-name", metavar="NAME", help="for --kit: the project's name (default: its folder name)")
    p.add_argument("--profiles", action="store_true", help="list the user profiles (synced with the hub first)")
    p.add_argument("--profile-add", metavar="NAME", help="add a user profile (with --home MACHINE)")
    p.add_argument("--home", metavar="MACHINE", help="for --profile-add: the machine its projects live on")
    p.add_argument("--profile-pin", metavar="NAME", help="set or change a profile's PIN (asks for it, hidden)")
    p.add_argument("--profile-remove", metavar="NAME", help="delete a profile on every machine (asks its PIN; "
                                                            "its project files are NOT touched)")
    p.add_argument("--version", action="store_true", help="print this AIStation's version")
    p.add_argument("--workspace", metavar="DIR", help="the project whose helpers the Team tab manages "
                                                       "('' = AIStation's own folder)")
    p.add_argument("--hub", metavar="HOST", help="the hub machine requests go to (its LAN IP or name; '' for none)")
    p.add_argument("--stand-in", metavar="NAME", help="this machine does NAME's jobs for now, within NAME's limits "
                   "(with --limits); \"\" ends it")
    p.add_argument("--limits", metavar="LIST", default="", help="for --stand-in: cpus=N,vram_mib=N,ram_gb=N")
    p.add_argument("--story-model", metavar="NAME", help="the Ollama model this machine's story jobs use (one "
                   "installed here, e.g. one made with a long context); \"\" turns story jobs off here")
    p.add_argument("--agent-model", metavar="NAME", help="the Ollama model agent jobs on this machine use when the "
                   "asker names none (one installed here, with tool calls, e.g. gpt-oss); \"\" unsets it")
    p.add_argument("--roles", metavar="LIST", help="set this machine's roles, e.g. image,video or hub "
                                                     f"(choices: {', '.join(roles.ROLES)}; '' for none)")
    p.add_argument("--cull-screenshots", action="store_true",
                   help="now: remove the oldest screenshots over the limits (rule C13: 100 / runs 300 / keep 50) in "
                        "every project on this machine (the daemon also does it once a day)")
    p.add_argument("--wol-check", action="store_true",
                   help="is THIS machine ready to be woken by Wake-on-LAN? (read-only; ethtool's lines need root: "
                        "sudo ethtool <iface> > /tmp/ethtool.txt, then add --ethtool /tmp/ethtool.txt)")
    p.add_argument("--push-local", action="store_true",
                   help="the commander's checkout only: run the full test suite, then send this code to the hub as a "
                        "local build (no GitHub release needed); the hub hands it out like a release")
    p.add_argument("--allow-push", metavar="MACHINE",
                   help="on the hub: take local builds from MACHINE (its name or address; again = add another)")
    p.add_argument("--ethtool", help="a file with `sudo ethtool <iface>`'s output (for --wol-check)")
    a = p.parse_args()

    if a.allow_push:
        cur = roles.setting("local_builds_from", [])
        cur = [x for x in cur if isinstance(x, str)] if isinstance(cur, list) else []
        if a.allow_push not in cur:
            roles.set_setting("local_builds_from", cur + [a.allow_push])
        print(f"this hub now takes local builds from: {', '.join(roles.setting('local_builds_from'))}")
        return 0
    if a.push_local:
        return push_local(a.port)
    if a.wol_check:
        from aistation import wolhere
        sys.exit(wolhere.check_here(a.ethtool))
    if a.cull_screenshots:
        from aistation import kit, screenshots
        total = 0
        for proj in kit.projects_here():
            r = screenshots.cull_project(proj)
            n = sum(len(v) for v in r.get("removed", {}).values())
            total += n
            print(f"{proj}: removed {n}" + (" (" + ", ".join(f"{k} {len(v)}" for k, v in r["removed"].items() if v)
                                           + ")" if n else ""))
        print(f"done: {total} removed")
        return 0

    if a.commander:
        import getpass
        from aistation import command
        try:
            cur = getpass.getpass(f"current commander {command.name()}'s PIN: ") if command.name() else None
            who = command.set_commander(a.commander, getpass.getpass(f"{a.commander}'s PIN: "), cur)
        except (PermissionError, ValueError) as e:
            print(f"can't: {e}", file=sys.stderr)
            return 1
        print(f"{who} is the commander: only {who} may change the helpers' rules and training setup here")
        return 0

    if a.auditor:
        import getpass
        from aistation import command
        try:
            who = command.set_auditor(a.auditor, getpass.getpass(f"the commander {command.name()}'s PIN: ")
                                      if command.name() else None)
        except (PermissionError, ValueError) as e:
            print(f"can't: {e}", file=sys.stderr)
            return 1
        print(f"{who} is the auditor; run --kit-all so every project's rules name {who}")
        return 0

    if a.kit or a.kit_all:
        from aistation import kit
        edit = [d.strip() for d in a.kit_edit.split(",") if d.strip()]
        projects = kit.projects_here() if a.kit_all else [a.kit]
        if a.kit_all and not projects:
            print("no projects known on this machine (add them on the Simple page, or set --workspace)")
            return 1
        items, seen = [], set()
        for pr in projects:
            for it in kit.check(kit.plan(pr, a.kit_name if a.kit else None, edit)):
                if it[0] not in seen:                 # the global AGENTS.md / skill: once
                    seen.add(it[0])
                    items.append(it)
        say = {"new": "new      ", "same": "same     ", "update": "UPDATE   ", "differs": "DIFFERS  ",
               "blocked": "SKIPPED  "}
        for path, _t, st, diff in items:
            if a.kit_all and st == "same":
                continue
            extra = {"differs": " (kept as is; the kit's version goes to .aistation-new)",
                     "blocked": " (differs, and a .aistation-new is already there)",
                     "update": " (AIStation's common rules, unedited: replaced by the newer version)"}.get(st, "")
            print(f"{say[st]}{path}{extra}")
            if diff:
                print("".join("    " + ln for ln in diff.splitlines(True)[:40]).rstrip())
        todo = [i for i in items if i[2] in ("new", "differs", "update")]
        if a.kit_all:
            print(f"{len(projects)} project(s): " + ", ".join(str(x) for x in projects))
        if not todo:
            print("nothing to write")
            return 0
        if input(f"write {len(todo)} file(s)? your own files are never changed [y/N] ").strip().lower() != "y":
            print("nothing written")
            return 1
        import getpass
        from aistation import command
        try:
            command.require(getpass.getpass(f"the commander's PIN ({command.name() or 'none set'}): ")
                            if command.name() else None, "set up or change the helpers' rules")
        except PermissionError as e:
            print(f"can't: {e}; nothing written", file=sys.stderr)
            return 1
        for p_ in kit.install(items):
            print(f"wrote {p_}")
        return 0

    if a.ask:
        from aistation import request
        quiet = (lambda t: print("  " + t, file=sys.stderr, flush=True)) if a.json else \
            (lambda t: print("  " + t, flush=True))
        try:
            params = json.loads(a.params)
            if not isinstance(params, dict):
                raise ValueError("--params must be a JSON object")
            if a.script:
                sf = pathlib.Path(a.script).expanduser()
                if not sf.is_file():
                    raise ValueError(f"there's no script file {a.script!r} here")
                params["script"] = sf.read_text(errors="replace")
            ins = {}
            for item in a.input:
                k, sep, v = item.partition("=")
                if not sep or not k or not v:
                    raise ValueError(f"--input wants KEY=FILE, not {item!r}")
                ins[k] = v
            r = request.ask_and_fetch(a.ask, params, a.to, progress=quiet, inputs=ins)
        except (ValueError, LookupError, OSError, NodeError) as e:
            if a.json:
                print(json.dumps({"state": "refused", "reason": str(e), "files": [], "notes": []}))
            else:
                print(f"can't: {e}", file=sys.stderr)
            return 1
        if a.json:
            r.pop("job", None)
            print(json.dumps(r))
            return 0 if r["state"] == "done" else 1
        for n in r["notes"]:
            print(f"note: {n}")
        if r["state"] != "done":
            print(f"{r['state']}: {r['reason']}", file=sys.stderr)
            return 1
        print("\n".join(f"saved: {f}" for f in r["files"]))
        return 0

    if a.selftest:
        cl = NodeClient(a.selftest, a.port)
        try:
            job = cl.submit("selftest", {"seconds": 3, "text": f"hello from {socket.gethostname()}"},
                            dest={"node": socket.gethostname()})
            print(f"{a.selftest}: {job['id']} queued on its {job['slot'].upper()}", flush=True)
            while job["state"] not in ("done", "failed", "cancelled", "lost"):
                time.sleep(1)
                job = cl.job(job["id"])
                print(f"  {job['state']} {job['progress']}% {job['reason']}", flush=True)
            if job["state"] != "done":
                print(f"{a.selftest}: job {job['state']}: {job['reason']}", file=sys.stderr)
                return 1
            path = cl.download(job["id"], job["outputs"][0], "aistation-output", "selftest.txt")
            print(f"ok: {path} ({path.read_text().strip()!r}, size and sha256 checked)")
            return 0
        except NodeError as e:
            print(f"{a.selftest}: {e}", file=sys.stderr)
            return 1

    if a.profiles or a.profile_add or a.profile_pin or a.profile_remove:
        import getpass
        from aistation import profiles, request
        host = request.hub_host()
        if host:
            print(profiles.sync(NodeClient(host, a.port)))
        try:
            if a.profile_add:
                p = profiles.add(a.profile_add, a.home or socket.gethostname())
                print(f"added {p['name']} (home {p['home']}); set its PIN with --profile-pin {p['id']}")
            if a.profile_pin:
                pid = profiles.slug(a.profile_pin)
                old = getpass.getpass("old PIN: ") if profiles.get(pid).get("pin") else None
                new = getpass.getpass("new PIN (4-8 digits): ")
                if getpass.getpass("again: ") != new:
                    print("the two PINs differ; nothing changed", file=sys.stderr)
                    return 1
                profiles.set_pin(pid, new, old)
                print("PIN set")
                if not host:
                    from aistation import command
                    note = command.settle()               # no hub: the first user here is the commander
                    if note:
                        print(note)
            if a.profile_remove:
                pid = profiles.slug(a.profile_remove)
                pin = getpass.getpass("its PIN: ") if profiles.get(pid).get("pin") else None
                profiles.remove(pid, pin)
                print(f"deleted {a.profile_remove} on every machine (as they sync); its project files are untouched")
        except (ValueError, KeyError, PermissionError) as e:
            print(f"can't: {e}", file=sys.stderr)
            return 1
        if host and (a.profile_add or a.profile_pin or a.profile_remove):
            print(profiles.sync(NodeClient(host, a.port)))
        for p in profiles.all_profiles():
            print(f"{p['name']:<12} home {p['home']:<12} {'PIN set' if p.get('pin') else 'no PIN yet':<10} "
                  f"{len(p['projects'])} project(s), {len(p['sessions'])} recent session(s)")
        return 0

    if a.version:
        from aistation import __version__
        print(f"AIStation {__version__}")
        return 0

    if a.workspace is not None:
        w = str(pathlib.Path(a.workspace).expanduser().resolve()) if a.workspace else ""
        if w and not pathlib.Path(w).is_dir():
            print(f"{w} isn't a folder", file=sys.stderr)
            return 2
        roles.set_setting("workspace", w)
        print(f"workspace: {w or team.ROOT} (restart the app to use it)")
        return 0

    if a.hub is not None:
        if a.hub:
            try:
                lan.resolve_lan(a.hub)
            except Exception as e:
                print(f"{a.hub}: {e}", file=sys.stderr)
                return 2
        roles.set_setting("hub", a.hub)
        up = a.hub and NodeClient(a.hub, a.port, secret=b"").ping()
        print(f"hub: {a.hub or 'none (requests run from this machine)'}" +
              (f" ({'answers' if up else 'does NOT answer now'})" if a.hub else ""))
        return 0

    if a.stand_in is not None:
        name = a.stand_in.strip()
        if not name:
            roles.set_setting("stand_in", None)
            print("stand-in ended: this machine's own limits apply again")
            return 0
        s = {"for": name}
        for part in filter(None, (x.strip() for x in a.limits.split(","))):
            k, _, v = part.partition("=")
            if k not in ("cpus", "vram_mib", "ram_gb") or not v.isdigit() or int(v) <= 0:
                print(f"--limits: {part!r}: use cpus=N, vram_mib=N, ram_gb=N", file=sys.stderr)
                return 2
            s[k] = int(v)
        roles.set_setting("stand_in", s)
        print(f"standing in for {name}: " + (", ".join(f"{k} {v}" for k, v in s.items() if k != "for") or "no limits")
              + " (cpus + VRAM applied; RAM only reported). Give this machine that machine's roles too (--roles).")
        return 0

    if a.agent_model is not None:
        name = a.agent_model.strip()
        if name:
            try:
                have = {m["name"] for m in ollama_api.models(ollama_api.GPU)}
            except Exception as e:
                print(f"this machine's Ollama didn't answer ({e}): can't check {name}", file=sys.stderr)
                return 1
            if name not in have:
                print(f"{name} isn't installed here; installed: {', '.join(sorted(have)) or 'none'}", file=sys.stderr)
                return 1
        roles.set_setting("agent_model", name or None)
        print(f"agent model: {name or 'none (agent jobs here need the asker to name a model)'}")
        return 0

    if a.story_model is not None:
        name = a.story_model.strip()
        if name:
            try:
                have = {m["name"] for m in ollama_api.models(ollama_api.GPU)}
            except Exception as e:
                print(f"this machine's Ollama didn't answer ({e}): can't check {name}", file=sys.stderr)
                return 1
            if name not in have:
                print(f"{name} isn't installed here; installed: {', '.join(sorted(have)) or 'none'}", file=sys.stderr)
                return 1
        roles.set_setting("story_model", name or None)
        print(f"story model: {name or 'none (story jobs off here)'}" +
              ("" if "story" in roles.roles() else "; this machine doesn't have the story role yet (--roles)"))
        return 0

    if a.roles is not None:
        try:
            got = roles.set_roles([r.strip() for r in a.roles.split(",") if r.strip()])
        except ValueError as e:
            print(e, file=sys.stderr)
            return 2
        print(f"roles: {', '.join(got) or 'none'}; caps now {roles.caps()}; tools found: "
              f"{', '.join(roles.summary()['tools']) or 'none'}")
        return 0

    for host in (a.wake, a.power):
        if host:
            try:
                lan.resolve_lan(host)
            except RuntimeError as e:
                print(e, file=sys.stderr)
                return 2
    if a.wake:
        mac = a.mac or next((n.get("mac") for n in nodes.load() if n["host"] == a.wake and n.get("mac")), None)
        c = NodeClient(a.wake, a.port, secret=b"")
        try:
            ok = power.wake_and_wait(c, mac, progress=lambda t: print(t, flush=True))
        except (RuntimeError, ValueError) as e:
            print(e, file=sys.stderr)
            return 2
        print(f"{a.wake}: {'awake' if ok else 'still not answering after 120 s'}")
        return 0 if ok else 1
    if a.power:
        try:
            print(json.dumps(NodeClient(a.power, a.port).power(), indent=2))
            return 0
        except (NodeError, RuntimeError) as e:
            print(f"{a.power}: {e}", file=sys.stderr)
            return 1

    if a.mcp:
        from aistation import mcp_server
        mcp_server.serve()
        return 0

    if a.work:
        try:
            w = NodeClient(a.work, a.port).work()
        except NodeError as e:
            print(f"{a.work} didn't answer ({e})", file=sys.stderr)
            return 1
        print(json.dumps(w, indent=2))
        return 0

    if a.add:
        try:
            info = NodeClient(a.add, a.port).info()
        except NodeError as e:
            print(f"{a.add} didn't answer ({e}): is its aistationd running, with the same secret?", file=sys.stderr)
            return 1
        try:
            e = nodes.add(a.add, a.port, name=info.get("host"), mac=a.mac or (info.get("iface") or {}).get("mac"))
        except (ValueError, OSError) as err:
            print(f"can't add {a.add}: {err}", file=sys.stderr)
            return 1
        print(f"added {e['name']} ({e['host']}:{e['port']}, mac {e['mac'] or '?'}, roles {info.get('roles')})")
        return 0

    if a.find:
        found = nodes.discover(lan.load_secret(), timeout=2)
        for n in found:
            print(f"{n['host']:20} {n['ip'] or n['from']:16} port {n['port']}  mac {n['mac'] or '?'}")
        if not found:
            print("none answered (daemons off, another secret, or a firewall blocking udp 11501)")
        return 0 if found else 1

    if a.set_secret:
        try:
            lan.set_secret(a.set_secret)
        except RuntimeError as e:
            print(f"{e}: paste the whole secret from --show-secret on the other machine (64 characters), "
                  f"not its 12-character fingerprint", file=sys.stderr)
            return 2
        print(f"secret saved to {lan.SECRET}; restart the daemon: systemctl --user restart aistationd")
        return 0
    if a.show_secret:
        print(lan.load_secret().decode())
        return 0
    for host in (a.ping, a.info):
        if host:
            try:
                lan.resolve_lan(host)
            except RuntimeError as e:
                print(e, file=sys.stderr)
                return 2
    if a.ping:
        up = NodeClient(a.ping, a.port, secret=b"").ping()
        print(f"{a.ping}: {'up' if up else 'no answer'}")
        return 0 if up else 1
    if a.uninstall:
        from aistation import uninstall
        parts = [x.strip() for x in a.uninstall.split(",") if x.strip()]
        bad = [x for x in parts if x not in uninstall.PARTS]
        if bad:
            print(f"unknown part(s): {', '.join(bad)} (choose from {', '.join(uninstall.PARTS)})", file=sys.stderr)
            return 2
        print("This removes from THIS machine:")
        for x in uninstall.PARTS:
            if x in parts:
                print(f"  - {uninstall.LABELS[x]}")
        if input("Type yes to uninstall: ").strip().lower() != "yes":
            print("nothing removed")
            return 1
        uninstall.run(parts)
        return 0

    if a.update:
        from aistation import update
        before = update.status().get("at")
        try:
            NodeClient("127.0.0.1", a.port).update_now()
        except NodeError as e:
            print(f"this machine's aistationd didn't answer ({e}); is it running?", file=sys.stderr)
            return 1
        print("checking (the hub may ask GitHub and download first)...", flush=True)
        for i in range(300):                       # GitHub + a download + an install can take a while
            time.sleep(1)
            s = update.status()
            if s.get("at") != before:
                break
            if i and i % 15 == 0:
                print(f"  still checking ({i} s)...", flush=True)
        else:
            print("no answer after 5 min: the check goes on in the background; see Settings or run --update again")
            return 1
        print(f"AIStation {s.get('installed') or s['version']}; newest: {s.get('latest') or '?'}; "
              f"{s.get('note', 'no result yet')}")
        if s.get("installed"):
            print("the daemon restarts itself now to use it (a few seconds)")
        return 0

    if a.idle_watch:
        from aistation import idlewatch
        print("sockets:", ", ".join(idlewatch.sockets()) or "none")
        w = idlewatch.IdleWatch(timeout_s=a.idle_watch, retry=5)
        w.start()
        last = None
        try:
            while True:
                try:
                    using = power.user_active(w)
                except Exception as e:
                    using = f"can't tell ({e}): counts as in use"
                now = (w.error, w.known, w.idle, using)
                if now != last:
                    print(time.strftime("%H:%M:%S"), f"desktop: {w.error or ('idle' if w.idle else 'input')}"
                          f"{'' if w.known or w.error else ' (not known yet)'}; in use: {using}"
                          f"{f'  [watching {w.mode}]' if w.mode and not w.error else ''}", flush=True)
                    last = now
                time.sleep(1)
        except KeyboardInterrupt:
            return 0

    if a.info:
        try:
            print(json.dumps(NodeClient(a.info, a.port).info(), indent=2))
            return 0
        except NodeError as e:
            print(f"{a.info}: {e}", file=sys.stderr)
            return 1

    secret = lan.load_secret()
    pw = watch = None
    if not a.no_power:
        from aistation import idlewatch
        watch = idlewatch.IdleWatch().start()   # is someone at the keyboard? (COSMIC never tells logind)
        pw = power.Power(lambda: {t: ollama_api.loaded(h) for t, h in (("gpu", ollama_api.GPU),
                                                                       ("cpu", ollama_api.CPU))},
                         unload=power.unload_all, sleep_now=power.suspend,
                         user_active=lambda: power.user_active(watch))
        pw.check()
        threading.Thread(target=pw.run_forever, daemon=True, name="aistation-power").start()
    from aistation import housekeeping             # rule C13: old screenshots culled once a day
    threading.Thread(target=housekeeping.run_forever, daemon=True, name="aistation-housekeeping").start()
    router = None
    if "hub" in roles.roles():
        from aistation import hub
        router = hub.Router(secret=secret)
    node = daemon.Node(port=a.port, power=pw, jobs=True, hub=router)
    if pw:
        pw.pending = node.jobs.waiting       # queued jobs keep a woken machine up too

    def cleanup():                        # finished jobs + hub results are kept 7 days
        while True:
            try:
                node.jobs.cleanup()
                uploads.cleanup()         # inputs no job took within a day
                if router:
                    router.cleanup()
            except Exception as e:
                team.log(f"jobs: cleanup failed: {e}")
            time.sleep(3600)
    threading.Thread(target=cleanup, daemon=True, name="aistation-cleanup").start()

    from aistation import request, update
    upd = {"hub_at": 0.0, "lock": threading.Lock()}

    def busy():
        n = node.jobs.waiting()
        return f"{n} job(s) running or queued" if n else None

    def update_check(now=False):
        """Hub: GitHub every 6 h (or now). Every machine: the hub's offer; installs it when idle."""
        if not upd["lock"].acquire(blocking=False):
            return "an update check is already running"
        try:
            if "hub" in roles.roles() and (now or time.monotonic() - upd["hub_at"] > update.HUB_EVERY):
                upd["hub_at"] = time.monotonic()
                try:
                    note = update.hub_fetch()
                    team.log(f"update: {note}")
                    if note.startswith("the hub fetched"):   # tell the awake machines now (not in up to 30 min)
                        told = update.poke_nodes(nodes.load(), lambda n: NodeClient(n["host"], n.get("port", a.port)))
                        team.log(f"update: told {', '.join(told) or 'no machine (none awake)'} to check now")
                except update.UpdateError as e:
                    # e.g. GitHub's archive answers 404 for a few seconds after a tag is pushed: try again at the
                    # next round (30 min), not in 6 hours
                    upd["hub_at"] = time.monotonic() - update.HUB_EVERY + update.NODE_EVERY
                    team.log(f"update: {e} (trying again in {update.NODE_EVERY // 60} min)")
            host = request.hub_host()
            if "hub" in roles.roles():
                client = update.LocalHub()
            elif host:
                client = NodeClient(host, a.port)
            else:
                return "no hub set: updates come through the hub"
            return update.node_check(client, busy=busy)
        finally:
            upd["lock"].release()
    node.update_check = update_check

    def updater():
        time.sleep(90)                    # let the machine settle (and the hub start) first
        while True:
            try:
                update_check()
            except Exception as e:
                team.log(f"update: check failed: {e}")
            time.sleep(update.NODE_EVERY)
    threading.Thread(target=updater, daemon=True, name="aistation-update").start()

    def card_watch():
        """M19: someone sits down (keyboard / mouse after an idle spell) while this machine works for another one:
        open the working-mode card in their session, once per busy spell."""
        spell, card = idlewatch.CardSpell(), None
        node.watch = watch
        while watch is not None:
            time.sleep(3)
            try:
                theirs = [j for j in node.work({}, "")["jobs"] if not j["from_here"]]
                here = watch.present()
                go = spell.step(bool(theirs), here)
                node.card_note = ("no other machine's work here" if not theirs else
                                  "shown for this busy spell" if spell.shown and not go else
                                  "waiting: someone must be away (idle), then come back" if not spell.away else
                                  "away seen: opens on the next keyboard / mouse input")
                if not go:
                    continue
                if card and card.poll() is None:
                    node.card_note = "a card is already open"
                    continue
                env = watch.session_env()
                if env is None:
                    spell.shown = False                  # no desktop to show it on: try again next round
                    node.card_note = "no desktop session to open it in"
                    continue
                card = subprocess.Popen([sys.executable, str(pathlib.Path(__file__).resolve().parent / "aistation.py"),
                                         "--working"], env=env, start_new_session=True,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                node.card_note = "opened"
                team.log(f"work: someone is at this machine: showing the working-mode card ({len(theirs)} job(s))")
            except Exception as e:
                team.log(f"work: the card watch failed: {e}")
    if not a.no_power:
        threading.Thread(target=card_watch, daemon=True, name="aistation-card").start()

    from aistation import lanmodels

    def local_models():
        if not any(roles.caps().values()):
            return []
        try:
            return [m["name"] for m in ollama_api.models()]
        except Exception:                 # this machine's Ollama is down / not installed: none of its own
            return []
    catalog = lanmodels.Catalog(local_models)

    def finder():
        """Every machine learns the LAN's machines (signed discovery) and keeps OpenCode's list of every model
        on the LAN (M20) up to date."""
        time.sleep(30)
        while True:
            try:
                got = nodes.learn(nodes.discover(secret, timeout=2))
                if got:
                    team.log(f"nodes: now knows {', '.join(got)}")
            except Exception as e:
                team.log(f"nodes: finding machines failed: {e}")
            try:
                lanmodels.write_opencode()        # once; OpenCode then reads the list itself (discovery)
            except Exception as e:
                team.log(f"models: updating OpenCode's list failed: {e}")
            time.sleep(600)
    threading.Thread(target=finder, daemon=True, name="aistation-finder").start()
    try:
        msrv = lanmodels.make_proxy(catalog, node.chat_local)
        threading.Thread(target=msrv.serve_forever, daemon=True, name="aistation-models").start()
        models_at = f", every LAN model on 127.0.0.1:{lanmodels.PROXY_PORT}"
    except OSError as e:
        models_at = f", NO model address ({lanmodels.PROXY_PORT}: {e})"
    srv = daemon.make_server(a.bind, a.port, secret, node)
    try:
        nodes.serve_discovery(secret, node.facts, bind=a.bind)
        disc = f", discovery on udp {nodes.DISCOVERY_PORT}"
    except OSError as e:
        disc = f", NO discovery (udp {nodes.DISCOVERY_PORT}: {e})"
    team.log(f"aistationd: started on {a.bind}:{a.port}{disc}{models_at}")
    print(f"aistationd on {a.bind}:{a.port} (LAN addresses only){disc}{models_at}", flush=True)
    def stop(*_):
        raise KeyboardInterrupt           # systemctl stop: leave serve_forever and clean up below
    signal.signal(signal.SIGTERM, stop)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        node.jobs.close()                 # running jobs end as "lost", with the reason
        if pw:
            pw.close()                    # let the machine sleep again
        team.log("aistationd: stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
