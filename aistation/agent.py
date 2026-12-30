"""M23 step 2: one role run end to end: the role file's tools and caps (runner_roles), its tools limited to those
(runner_tools + the build tool), the loop (runner.run) with a chat function (runner_chat in real use). Written by gpt-oss-20b against Claude's fixed tests (2026-12-30, round 4), reviewed and fixed by Claude."""

import time
from typing import Any, Callable, Dict, List

from . import runner, runner_build, runner_roles, runner_tools


class RoleTools:
    """Tool wrapper that enforces a role's allowed tools and step cap."""

    def __init__(self, project: str, role: Dict[str, Any], max_calls: int = 50,
                 build: Callable[[str, str], Dict[str, Any]] = runner_build.build, out: str | None = None,
                 record_kind: str | None = None):
        self.project = project
        self.role = role
        self.max_calls = max_calls
        self.build = build
        self.tools = runner_tools.Tools(project, role["name"], max_calls, out=out, record_kind=record_kind)
        # use the same list for logging
        self.log = self.tools.log

    def call(self, name: str, args: Any) -> Dict[str, Any]:
        # 1. step cap check
        if len(self.log) >= self.max_calls:
            result = {"ok": False,
                      "reason": f"step cap reached ({self.max_calls} tool calls)"}
            self.log.append({"tool": name, "args": args, "ok": False})
            return result

        # 2. tool allowed?
        if name not in self.role["tools"]:
            allowed = ", ".join(self.role["tools"])
            result = {"ok": False,
                      "reason": f"the role {self.role['name']} may not use {name!r}: it may use {allowed}"}
            self.log.append({"tool": name, "args": args, "ok": False})
            return result

        # 3. build special handling
        if name == "build":
            if not isinstance(args, dict) or set(args.keys()) != {"kind"}:
                result = {"ok": False,
                          "reason": f"the arguments of build must be {{\"kind\": ...}} with one of "
                                    f"{', '.join(sorted(runner_build.KINDS))}, not {args!r:.100}"}
                self.log.append({"tool": name, "args": args, "ok": False})
                return result
            kind = args["kind"]
            result = self.build(self.project, kind)
            self.log.append({"tool": name, "args": args, "ok": result.get("ok", False)})
            return result

        # 4. normal tool call
        return self.tools.call(name, args)


def specs_for(role: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return the OpenAI tool specs for the tools allowed by *role*."""
    specs = []
    for spec in runner.specs():
        name = spec["function"]["name"]
        if name in role["tools"]:
            specs.append(spec)
    if "build" in role["tools"]:
        build_spec = {
            "type": "function",
            "function": {
                "name": "build",
                "description": "Build a project",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "kind": {"type": "string", "enum": sorted(runner_build.KINDS)}
                    },
                    "required": ["kind"],
                },
            },
        }
        specs.append(build_spec)
    return specs


def run_role(project: str,
             role_path: str,
             task: str,
             chat: Callable[[List[Dict[str, Any]], List[Dict[str, Any]]], Dict[str, Any]],
             log_path: str | None = None,
             build: Callable[[str, str], Dict[str, Any]] = runner_build.build,
             clock: Callable[[], float] = time.monotonic,
             out: str | None = None, record_kind: str | None = None) -> Dict[str, Any]:
    """Load a role file and run a task with the agent. out: where its records and diffs go (default: the project)."""
    load_res = runner_roles.load(role_path)
    if not load_res["ok"]:
        return {"ok": False,
                "stopped": f"the role could not be loaded: {load_res['reason']}",
                "steps": 0,
                "role": None}

    role = load_res["role"]
    tools = RoleTools(project, role, build=build, out=out, record_kind=record_kind)

    def chat2(messages: List[Dict[str, Any]], specs: List[Dict[str, Any]]):
        # provide only the role's tools to the model
        return chat(messages, specs_for(role))

    run_res = runner.run(
        chat=chat2,
        tools=tools,
        system=role["prompt"],
        task=task,
        max_steps=role["max_steps"],
        max_seconds=role["max_seconds"],
        max_tokens=role["max_tokens"],
        log_path=log_path,
        clock=clock,
        requires=role.get("requires") or [],
    )
    missing = [t for t in role.get("requires") or [] if t not in {e.get("tool") for e in tools.log if e.get("ok")}]
    if missing:
        run_res["missing"] = missing                   # finished without what the role requires: said plainly
    run_res["role"] = role["name"]
    run_res["calls"] = len(tools.log)
    return run_res
