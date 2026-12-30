"""
Build and test runner for AIStation.
Provides a fixed set of build commands that can be invoked by the model.
"""

import os
import subprocess
import shutil

# Supported build kinds and their command arguments.
KINDS = {
    "python-tests": [
        "python3",
        "-m",
        "unittest",
        "discover",
        "-s",
        "tests",
        "-t",
        ".",
    ],
    "python-compile": ["python3", "-m", "compileall", "-q", "."],
    "dotnet-build": ["dotnet", "build", "--nologo", "-v", "q"],
    "cargo-check": ["cargo", "check", "--quiet"],
    "shell-syntax": [],  # handled specially
}

MAX_OUTPUT = 12000  # maximum characters of output to return


def _find_shell_scripts(project_root):
    """Return a globally sorted list of .sh files (full paths) in project_root,
    skipping hidden directories."""
    scripts = []
    for root, dirs, files in os.walk(project_root):
        # skip hidden directories
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for f in files:
            if f.endswith(".sh"):
                scripts.append(os.path.join(root, f))
    return sorted(scripts)


def build(project, kind, timeout=600, run=subprocess.run):
    """
    Run a fixed build or test command in the given project folder.

    Returns a dict with keys:
        ok (bool), passed (bool), code (int|None), output (str), note (str, optional)
    """
    # Validate kind
    if not isinstance(kind, str) or kind not in KINDS:
        return {
            "ok": False,
            "reason": f"unknown build kind {kind!r}: the kinds are {list(KINDS.keys())}",
        }

    project_real = os.path.realpath(project)

    # Handle shell-syntax specially
    if kind == "shell-syntax":
        if not os.path.isdir(project_real):
            return {
                "ok": False,
                "reason": f"project folder {project!r} does not exist",
            }
        scripts = _find_shell_scripts(project_real)
        if not scripts:
            return {"ok": True, "passed": True, "code": 0, "output": "no shell scripts found"}

        program = "bash"
        if shutil.which(program) is None:
            return {
                "ok": False,
                "reason": f"{program} is not installed on this machine, so {kind} can't run",
            }

        env_copy = os.environ.copy()
        env_copy["PYTHONDONTWRITEBYTECODE"] = "1"
        for script in scripts:
            try:
                res = run(
                    [program, "-n", script],
                    cwd=project_real,
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    env=env_copy,
                )
            except subprocess.TimeoutExpired:
                return {
                    "ok": True,
                    "passed": False,
                    "code": None,
                    "output": "",
                    "note": f"stopped after {timeout} s",
                }
            except Exception as exc:
                return {
                    "ok": False,
                    "reason": f"{kind} could not run: {exc}",
                }
            if res.returncode != 0:
                rel_path = os.path.relpath(script, project_real)
                output = f"{rel_path}: {res.stdout + res.stderr}"
                note = None
                if len(output) > MAX_OUTPUT:
                    cut = len(output) - MAX_OUTPUT
                    output = output[-MAX_OUTPUT:]
                    note = f"{cut} earlier characters cut"
                result = {
                    "ok": True,
                    "passed": False,
                    "code": res.returncode,
                    "output": output,
                }
                if note:
                    result["note"] = note
                return result
        # All scripts passed
        return {"ok": True, "passed": True, "code": 0, "output": ""}

    # Normal kinds
    argv = KINDS[kind]
    program = argv[0]
    # Check program existence before verifying the project folder
    if shutil.which(program) is None:
        return {
            "ok": False,
            "reason": f"{program} is not installed on this machine, so {kind} can't run",
        }

    if not os.path.isdir(project_real):
        return {
            "ok": False,
            "reason": f"project folder {project!r} does not exist",
        }

    # For python-tests, ensure tests package exists for discovery

    env_copy = os.environ.copy()
    env_copy["PYTHONDONTWRITEBYTECODE"] = "1"

    try:
        res = run(
            argv,
            cwd=project_real,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env_copy,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": True,
            "passed": False,
            "code": None,
            "output": "",
            "note": f"stopped after {timeout} s",
        }
    except Exception as exc:
        return {"ok": False, "reason": f"{kind} could not run: {exc}"}

    output = res.stdout + res.stderr
    note = None
    if len(output) > MAX_OUTPUT:
        cut = len(output) - MAX_OUTPUT
        output = output[-MAX_OUTPUT:]
        note = f"{cut} earlier characters cut"

    result = {
        "ok": True,
        "passed": res.returncode == 0,
        "code": res.returncode,
        "output": output,
    }
    if note:
        result["note"] = note
    return result
