"""M23 step 2: the agent loop. The model (a chat function) calls the fixed tools of runner_tools until it answers
without a tool call or a cap stops it; every step goes into a JSON-lines log. Written by gpt-oss-20b against
Claude's fixed tests (2026-12-30, round 3), reviewed and fixed by Claude."""

import json
import time
from typing import Any, Callable, Dict, List, Union


def specs() -> List[Dict[str, Any]]:
    """Return OpenAI-compatible tool specification list for the five tools."""
    def _schema(params: Dict[str, tuple]) -> Dict[str, Any]:
        properties = {k: {"type": typ} for k, (typ, _) in params.items()}
        required = [k for k, (_, req) in params.items() if req]
        return {"type": "object", "properties": properties, "required": required}

    return [
        {
            "type": "function",
            "function": {
                "name": "read",
                "description": "Read numbered lines from a file",
                "parameters": _schema(
                    {"path": ("string", True), "start": ("integer", False), "end": ("integer", False)}
                ),
            },
        },
        {
            "type": "function",
            "function": {
                "name": "grep",
                "description": "Search for a regex pattern in files",
                "parameters": _schema(
                    {"pattern": ("string", True), "path": ("string", False)}
                ),
            },
        },
        {
            "type": "function",
            "function": {
                "name": "glob",
                "description": "Glob for files inside the project",
                "parameters": _schema({"pattern": ("string", True)}),
            },
        },
        {
            "type": "function",
            "function": {
                "name": "write_record",
                "description": "Create a new record file inside .ai/records/<agent>/",
                "parameters": _schema(
                    {"name": ("string", True), "text": ("string", True)}
                ),
            },
        },
        {
            "type": "function",
            "function": {
                "name": "propose_diff",
                "description": "Store a unified diff proposal",
                "parameters": _schema({"text": ("string", True)}),
            },
        },
    ]


def _log_event(
    log_path: Union[str, None], start_time: float, event: Dict[str, Any], clock: Callable[[], float] = time.monotonic
) -> None:
    """Append a single event to the log file ("t" by the run's own clock)."""
    if log_path is None:
        return
    t = round(clock() - start_time, 1)
    entry: Dict[str, Any] = {"t": t, **event}
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def run(
    chat: Callable[[List[Dict[str, Any]], List[Dict[str, Any]]], Dict[str, Any]],
    tools: Any,
    system: str,
    task: str,
    max_steps: int = 20,
    max_seconds: int = 600,
    max_tokens: int = 60000,
    log_path: Union[str, None] = None,
    clock: Callable[[], float] = time.monotonic,
) -> Dict[str, Any]:
    """Execute the model‑tool interaction loop."""
    messages: List[Dict[str, Any]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": task},
    ]

    tool_specs = specs()
    start_time = clock()
    last_content: str | None = None
    steps = 0
    total_tokens = 0
    stopped = ""
    ok = False

    _log_event(log_path, start_time, clock=clock, event={"event": "start", "task": task})

    while True:
        # Caps checked before each chat call
        elapsed = clock() - start_time
        if steps >= max_steps:
            stopped = f"step cap reached ({max_steps} steps)"
            ok = False
            break
        if elapsed >= max_seconds:
            stopped = f"time cap reached ({max_seconds} s)"
            ok = False
            break
        if total_tokens >= max_tokens:                 # BEFORE the call (card): a finished answer is never lost
            stopped = f"token cap reached ({max_tokens} tokens)"
            ok = False
            break

        try:
            reply = chat(messages, tool_specs)
        except Exception as e:
            stopped = f"the model call failed: {e}"
            ok = False
            break

        if not isinstance(reply, dict):
            stopped = f"the model call failed: the reply is not a message: {reply!r:.200}"
            ok = False
            break
        usage = reply.get("usage") or {}
        total_tokens += usage.get("total_tokens") or 0
        calls = reply.get("tool_calls") or []           # some servers send null

        assistant_content = reply.get("content")
        last_content = assistant_content

        assistant_msg: Dict[str, Any] = {"role": "assistant", "content": assistant_content}
        if "tool_calls" in reply:
            assistant_msg["tool_calls"] = reply["tool_calls"]      # exactly as sent (card)
        messages.append(assistant_msg)

        tool_names = [str((tc.get("function") or {}).get("name")) if isinstance(tc, dict) else "?" for tc in calls]
        _log_event(
            log_path,
            start_time,
            clock=clock,
            event={"event": "reply", "step": steps + 1, "content": assistant_content, "tool_calls": tool_names},
        )

        any_tool = False

        for tc in calls:
            any_tool = True
            fn = (tc.get("function") or {}) if isinstance(tc, dict) else {}
            name = fn.get("name")
            args_str = fn.get("arguments")
            tool_id = tc.get("id", "") if isinstance(tc, dict) else ""
            parsed_args = None                          # never the previous call's arguments
            try:
                parsed_args = json.loads(args_str) if isinstance(args_str, str) else args_str
                if not isinstance(parsed_args, dict):
                    raise ValueError
            except Exception:
                parsed_args = None
                result = {
                    "ok": False,
                    "reason": f"the arguments of {name} are not a JSON object: {args_str!r:.200}",
                }
            else:
                result = tools.call(name, parsed_args)

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_id,
                    "content": json.dumps(result),
                }
            )

            tool_event: Dict[str, Any] = {
                "event": "tool",
                "name": name,
                "args": parsed_args if parsed_args is not None else args_str,
                "ok": result["ok"],
            }
            if not result["ok"]:
                tool_event["reason"] = result["reason"]
            _log_event(log_path, start_time, tool_event, clock)

        steps += 1

        if not any_tool:
            stopped = "done"
            ok = True
            break

    _log_event(log_path, start_time, clock=clock, event={"event": "stop", "stopped": stopped, "ok": ok})
    return {
        "ok": ok,
        "answer": last_content if last_content is not None else "",
        "stopped": stopped,
        "steps": steps,
        "tokens": total_tokens,
        "seconds": round(clock() - start_time, 2),
    }
