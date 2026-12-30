"""The "agent" job (M23, decided 2026-12-30): a helper role works on a task card in a project ON THIS MACHINE, for any
user of the LAN, READ-ONLY: it reads the project, and everything it writes (its diff proposals, its record) goes into
the job's own folder, so it comes back to the asker and is saved on the asker's side. The project is never changed.

Run by jobs.py in the job folder: agent.py --project-dir DIR --role FILE --model NAME --card-file FILE [--ollama URL]
[--review-role FILE --review-model NAME --rounds N]. Writes into out/: result.json, run.jsonl (every step), report.md
(readable), proposal-<role>-<n>.diff (each diff, in the form `git apply` takes, against the project as it is here),
record-<role>-<name>.md (the helpers' records). With a review role: the two as a pair (agent_pair: builder -> diffcheck ->
reviewer, findings back, up to N rounds); every role run's log is NN-<role>.jsonl + NN-<role>.md, report.md is the
pair's summary and final.diff the last diff.
"""
import argparse
import json
import os
import pathlib
import shutil
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from aistation import agent, agent_pair, citecheck, runner_chat  # noqa: E402


def collect(work, out):
    """Flattens the helper's writes (work/.ai/proposals/<agent>/<n>.diff, work/.ai/records/<agent>/<name>.md) into
    out/ (a job returns only the files directly in out/). Returns the names written."""
    names = []
    for kind, prefix in (("proposals", "proposal-"), ("records", "record-")):
        for f in sorted((work / ".ai" / kind).glob("*/*")):
            if f.is_file() and not f.is_symlink():
                name = f"{prefix}{f.parent.name}-{f.name}"      # the role's name in it: two roles never collide
                shutil.copyfile(f, out / name)
                names.append(name)
    return names


def cites(project, result, out):
    """The citation check of the final answer and every record that came back (2026-12-30)."""
    text = (result.get("answer") or "") + "\n" + "\n".join(
        (out / n).read_text(errors="replace") for n in result.get("files", []) if n.startswith("record-"))
    c = citecheck.check(project, text)
    result["citations"] = {"checked": c["checked"], "wrong": c["wrong"]}
    return citecheck.summary(c)


def report(log, result):
    try:
        from aistation import agent_report
        return agent_report.report_file(str(log), result)
    except ImportError:                          # agent_report not installed yet: the raw facts
        return "# Run report\n\n```\n" + json.dumps(result, indent=1) + "\n```\n"


def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument("--project-dir", required=True)
    a.add_argument("--role", required=True)
    a.add_argument("--model", required=True)
    a.add_argument("--card-file", required=True)
    a.add_argument("--ollama", default="http://127.0.0.1:11434/v1")
    a.add_argument("--review-role")
    a.add_argument("--review-model")
    a.add_argument("--rounds", type=int, default=3)
    a.add_argument("--num-ctx", type=int, default=None)
    a.add_argument("--record-kind", choices=("log", "bug", "find"), default=None)
    a = a.parse_args(argv)
    if a.review_role:
        return pair(a)
    out = pathlib.Path("out").resolve()
    work = pathlib.Path("work").resolve()       # the helper's writes: never inside the project
    work.mkdir(exist_ok=True)
    log = out / "run.jsonl"
    card = pathlib.Path(a.card_file).read_text(errors="replace")
    print(f"agent job: role {pathlib.Path(a.role).stem}, model {a.model}, project {os.path.basename(a.project_dir)} "
          f"(read-only), card {len(card)} characters", flush=True)
    t = time.time()
    r = agent.run_role(a.project_dir, a.role, card, runner_chat.make_chat(a.model, base_url=a.ollama, num_ctx=a.num_ctx),
                       log_path=str(log), out=str(work), record_kind=a.record_kind)
    r["wall_s"] = round(time.time() - t, 1)
    r["files"] = collect(work, out)
    said = cites(a.project_dir, r, out)
    (out / "result.json").write_text(json.dumps(r, indent=1))
    (out / "report.md").write_text(report(log, r) + "\n## Citation check\n\n" + said + "\n")
    print(f"agent job: {said.splitlines()[0]}", flush=True)
    print(f"agent job: {'done' if r.get('ok') else 'stopped'}: {r.get('stopped')}; {r.get('steps')} steps, "
          f"{r['wall_s']} s; files: {', '.join(r['files']) or 'none'}", flush=True)
    return 0 if r.get("ok") else 1


def pair(a):
    out = pathlib.Path("out").resolve()
    work = pathlib.Path("work").resolve()
    work.mkdir(exist_ok=True)
    card = pathlib.Path(a.card_file).read_text(errors="replace")
    review_model = a.review_model or a.model
    print(f"agent job (pair): {pathlib.Path(a.role).stem} ({a.model}) + {pathlib.Path(a.review_role).stem} "
          f"({review_model}), up to {a.rounds} rounds, project {os.path.basename(a.project_dir)} (read-only)", flush=True)
    n = {"i": 0}

    def logged(project, role_path, task, chat, **kw):
        n["i"] += 1
        stem = f"{n['i']:02d}-{pathlib.Path(role_path).stem}"
        if pathlib.Path(role_path).resolve() == pathlib.Path(a.role).resolve() and a.record_kind:
            kw["record_kind"] = a.record_kind          # the builder's record; the reviewer names its own
        r = agent.run_role(project, role_path, task, chat, log_path=str(out / f"{stem}.jsonl"), **kw)
        (out / f"{stem}.md").write_text(report(out / f"{stem}.jsonl", r))
        print(f"agent job: {stem}: {r.get('stopped')} ({r.get('steps')} steps, {r.get('seconds')} s)", flush=True)
        return r
    t = time.time()
    r = agent_pair.run(a.project_dir, card, a.role, a.review_role,
                       runner_chat.make_chat(a.model, base_url=a.ollama, num_ctx=a.num_ctx),
                       runner_chat.make_chat(review_model, base_url=a.ollama, num_ctx=a.num_ctx), max_rounds=a.rounds,
                       log=lambda s: print(f"agent job: {s}", flush=True), run=logged, out=str(work))
    r["wall_s"] = round(time.time() - t, 1)
    r["files"] = collect(work, out)
    if r.get("diff"):
        (out / "final.diff").write_text(r["diff"])
        r["files"].append("final.diff")
    said = cites(a.project_dir, r, out)
    (out / "result.json").write_text(json.dumps(r, indent=1, default=str))
    lines = [f"# Pair report\n\n{'APPROVED' if r.get('ok') else 'NOT approved'}: {r.get('stopped')} | rounds "
             f"{r.get('rounds')} | {r['wall_s']} s\n\n## Rounds"]
    for h in r.get("history") or []:
        lines.append(f"- round {h.get('round')}: check {'passed' if h.get('passed') else 'FAILED'}, "
                     f"{'approved' if h.get('approve') else 'not approved'}" +
                     "".join(f"\n  - {f}" for f in h.get("findings") or []))
    lines.append("\n## Final diff\n\n```diff\n" + (r.get("diff") or "(none)") + "\n```\n\nEach role run: NN-<role>.md.\n\n## Citation check\n\n" + said)
    (out / "report.md").write_text("\n".join(lines) + "\n")
    print(f"agent job: {'APPROVED' if r.get('ok') else 'not approved'}: {r.get('stopped')}; files: "
          f"{', '.join(r['files']) or 'none'}", flush=True)
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
