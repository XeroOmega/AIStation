"""AIStation as tools for any model (the commander, 2026-12-29: "models should be able to call skills when they
need them, if the resources are available on any available host").

An MCP server on stdio (`aistationd.py --mcp`; OpenCode starts it, see opencode_setup.py). Two fixed tools:
- job_types: every job type, what it takes, and which machine on the LAN could run it right now (or why none can).
- ask_job: runs ONE job of a fixed type on the best machine (the hub picks, wakes it if needed) and saves the result
  into the project; it returns the saved paths, or the exact reason it didn't run.
Nothing else: no commands; results only into the project's aistation-output/; input files only from inside
the project (a model can't send ~/.ssh or anything else outside it). The hub, the signed requests and every job type's own checks stay in charge.
"""
import json
import os
import sys

from . import __version__

PROTOCOL = "2025-06-18"                    # classic MCP; OpenCode's entry says protocol "legacy"

# What each job type takes (the job type's own check() still decides).
HELP = {
    "image": ('a picture from a prompt. params: {"prompt": text, "width": 256-1536 step 64 (1024), "height": same, '
              '"steps": 1-30 (8), "count": 1-4 (1), "seed": number (optional)}'),
    "story-writer": 'a whole story. params: {"prompt": what to write, "words": 100-8000 (1500)}',
    "story-draft": ('a story plan: premise, characters, scene outline, an opening scene. params: {"prompt": the idea, '
                    '"words": 100-8000 (1500)}'),
    "story-review": ('an editor\'s review of a text. inputs: {"text": a text file}. params: {"prompt": notes '
                     '(optional), "words": 100-8000 (600)}'),
    "transcribe": ('speech to text: transcript .txt/.srt/.vtt. inputs: {"audio": an audio or video file}. params: '
                   '{"language": "en" (default), "auto", or a code like "de"}'),
    "take": ('a voice-acting take cleaned up and checked against ACX audiobook specs. inputs: {"audio": the '
             'recording}. params: {"script": the text read (optional: then missed / changed words are listed)}'),
    "checksum": 'checks a file travels intact. inputs: {"file": any file}. params: {}',
    "agent": ('a helper role works on a task card in a project on the machine that has it, READ-ONLY there: its diff '
              'proposals (checked to apply), its record and a report come back here. params: {"project": a project '
              'name (see below), "card": the task, "role": "builder" (default) or another read-only role, "model": '
              'optional, "review": optional second role (e.g. "debugger") that reviews each diff as a pair, '
              '"review_model": optional, "rounds": 1-5 (3), "record_kind": optional log/bug/find (the record must be that kind)}'),
    "selftest": 'checks AIStation itself. params: {"seconds": 0-120, "text": text}',
}

TOOLS = [
    {"name": "job_types",
     "description": "List AIStation's job types on this LAN (pictures, stories, story drafts and reviews, "
                    "transcripts, voice takes ...), what each takes, and which machine could run each one RIGHT NOW "
                    "or exactly why none can. Call it before ask_job.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "ask_job",
     "description": "Run one AIStation job on the best machine of this LAN (it may wake one; a big job can take "
                    "minutes) and save the result in the project's aistation-output/ folder. Returns the saved "
                    "file paths, or the exact reason it didn't run (tell the user that reason word for word).",
     "inputSchema": {"type": "object", "properties": {
         "type": {"type": "string", "description": "a job type from job_types"},
         "params": {"type": "object", "description": "the job's settings (see job_types)"},
         "inputs": {"type": "object", "additionalProperties": {"type": "string"},
                    "description": "files the job takes: {key: path}, e.g. {\"audio\": \"take1.wav\"}"},
         "project": {"type": "string", "description": "the project folder (default: the session's folder)"}},
         "required": ["type"], "additionalProperties": False}},
]


def job_types(availability=None):
    from . import jobs, request
    from .hub import JOB_ROLE
    try:
        can, notes = (availability or request.availability)()
    except Exception as e:                   # the hub (or this machine's judging) failed: still list the types
        can, notes = {}, [f"couldn't ask which machines are free ({e})"]
    lines = notes[:]
    for t in sorted(jobs.TYPES):
        jt = jobs.TYPES[t]
        c = can.get(t) or {}
        now = (f"can run now: {c['best']}" if c.get("ok") else
               "no machine can run it now: " + "; ".join(c.get("why_not") or ["unknown"]) if c else "")
        role = JOB_ROLE.get(t) or "any"
        lines.append(f"- {t} (role {role}, {jt.slot.upper()} slot): {HELP.get(t, '')}. {now}".rstrip(". ") + ".")
    return "\n".join(lines)


def ask_job(args, ask=None, cwd=None):
    from . import request
    jtype, params, inputs = args.get("type"), args.get("params") or {}, args.get("inputs") or {}
    project = args.get("project") or cwd or os.getcwd()
    if not isinstance(params, dict) or not isinstance(inputs, dict):
        return {"state": "refused", "reason": "params and inputs must be objects", "files": [], "notes": []}
    base = os.path.realpath(os.path.expanduser(project))
    ins = {}
    for k, v in inputs.items():
        if not isinstance(v, str):
            return {"state": "refused", "reason": f"input {k!r} must be a file path", "files": [], "notes": []}
        full = os.path.realpath(os.path.join(base, os.path.expanduser(v)))
        if os.path.commonpath([full, base]) != base:      # a model never sends files from outside the project
            return {"state": "refused", "reason": f"input {k!r} ({v}) is outside the project folder {base}: only "
                                                  f"the project's own files can be sent", "files": [], "notes": []}
        ins[k] = full
    try:
        r = (ask or request.ask_and_fetch)(jtype, params, base, progress=lambda text: None, inputs=ins,
                                           timeout=6 * 3600)
    except Exception as e:                   # every refusal says why (ValueError / LookupError / NodeError ...)
        return {"state": "refused", "reason": str(e), "files": [], "notes": []}
    r.pop("job", None)
    return r


def handle(msg, availability=None, ask=None, cwd=None):
    """One JSON-RPC message -> its reply (or None for a notification)."""
    mid, method = msg.get("id"), msg.get("method")
    if mid is None:                          # notifications (initialized, cancelled ...): nothing to answer
        return None
    if method == "initialize":
        want = (msg.get("params") or {}).get("protocolVersion") or PROTOCOL
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": want, "capabilities": {"tools": {}},
            "serverInfo": {"name": "aistation", "version": __version__},
            "instructions": "AIStation runs fixed job types (pictures, stories, transcripts, voice takes) on the "
                            "best machine of this LAN. Call job_types first, then ask_job."}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        p = msg.get("params") or {}
        name, args = p.get("name"), p.get("arguments") or {}
        if name == "job_types":
            text, err = job_types(availability), False
        elif name == "ask_job":
            r = ask_job(args, ask, cwd)
            text, err = json.dumps(r), r.get("state") != "done"
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"no tool {name!r}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}],
                                                         "isError": err}}
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"no method {method!r}"}}


def serve(inp=sys.stdin, out=sys.stdout, **kw):
    """Newline-delimited JSON-RPC on stdio (the MCP stdio transport). Logs never go to stdout."""
    for line in inp:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "not JSON"}}
        else:
            reply = handle(msg, **kw) if isinstance(msg, dict) else None
        if reply is not None:
            out.write(json.dumps(reply) + "\n")
            out.flush()
