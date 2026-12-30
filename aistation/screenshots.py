"""Common rule C13: a project's screenshots live in its own .work/screenshots/ (work 100, runs/ 300, keep/ 50),
the oldest culled first; only files named YYYYMMDD-HHMMSS_<what>.png|jpg are ever counted or removed.
 Written by gpt-oss-20b against Claude's fixed tests (2026-12-30, round 4), reviewed and fixed by Claude."""

import os
import re
import datetime
from pathlib import Path
from typing import Dict, List, Union

# Configuration
LIMITS: Dict[str, int] = {"work": 100, "runs": 300, "keep": 50}
NAME_RE = re.compile(r"^\d{8}-\d{6}_[a-z0-9-]{1,48}\.(png|jpg)$")


def folder(project: Union[str, Path], kind: str) -> Path:
    """
    Return the screenshots folder for a project and kind.
    Raises ValueError if kind is not in LIMITS.
    """
    if kind not in LIMITS:
        raise ValueError(f"unknown kind {kind!r}")
    base = Path(project) / ".work" / "screenshots"
    return base if kind == "work" else base / kind


def save(
    project: Union[str, Path],
    data: bytes,
    what: str,
    kind: str = "work",
    now: datetime.datetime = None,
    ext: str = "png",
) -> Dict[str, Union[bool, str, List[str]]]:
    """
    Save a screenshot for a project.
    """
    project_path = Path(project)

    # Validate project path
    if not project_path.is_dir():
        return {"ok": False, "reason": f"the project folder {project_path} does not exist"}

    # Validate kind
    if kind not in LIMITS:
        return {"ok": False, "reason": f"{kind} not a valid kind; valid kinds are work, runs, keep"}

    # Validate extension
    if ext not in ("png", "jpg"):
        return {"ok": False, "reason": f"{ext} is not a supported extension; valid extensions are png, jpg"}

    # Validate what
    if not isinstance(what, str) or not re.fullmatch(r"[a-z0-9-]{1,40}", what):
        return {"ok": False, "reason": f"{what} is not a valid name; must match ^[a-z0-9-]{{1,40}}$"}

    # Validate data
    if not isinstance(data, bytes):
        return {"ok": False, "reason": "bytes are required"}
    if len(data) == 0:
        return {"ok": False, "reason": "data must not be empty"}

    # Prepare name and path
    if now is None:
        now = datetime.datetime.now()
    base_name = now.strftime("%Y%m%d-%H%M%S") + "_" + what
    folder_path = folder(project_path, kind)
    name = f"{base_name}.{ext}"
    full_path = folder_path / name

    # Resolve collision
    idx = 2
    while full_path.exists():
        name = f"{base_name}-{idx}.{ext}"
        full_path = folder_path / name
        idx += 1

    # Write file atomically
    tmp_path = full_path.with_suffix(full_path.suffix + ".tmp")
    try:
        folder_path.mkdir(parents=True, exist_ok=True)
        tmp_path.write_bytes(data)
        os.replace(tmp_path, full_path)
    except Exception as exc:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        return {"ok": False, "reason": f"the screenshot could not be written to {folder_path}: {exc}"}

    # Cull the folder
    culled_result = cull(full_path.parent, LIMITS[kind])
    culled = culled_result.get("removed", [])

    return {"ok": True, "path": str(full_path), "culled": culled}


def cull(path: Path, keep: int) -> Dict[str, Union[bool, List[str]]]:
    """
    Remove oldest files in a folder beyond 'keep'.
    """
    if not isinstance(keep, int) or isinstance(keep, bool) or keep < 0:
        return {"ok": False, "reason": f"keep must be a whole number of 0 or more, not {keep!r}"}
    path = Path(path)
    if not path.is_dir():
        return {"ok": True, "removed": []}

    candidates = [
        p
        for p in path.iterdir()
        if p.is_file() and not p.is_symlink() and NAME_RE.match(p.name)
    ]
    names = sorted(p.name for p in candidates)
    to_remove = names[: max(0, len(names) - keep)]

    removed: List[str] = []
    for name in to_remove:
        p = path / name
        try:
            p.unlink()
            removed.append(name)
        except Exception:
            pass

    return {"ok": True, "removed": removed}


def cull_project(project: Union[str, Path]) -> Dict[str, Union[bool, Dict[str, List[str]]]]:
    """
    Cull all three screenshot folders for a project.
    """
    project_path = Path(project)
    results: Dict[str, List[str]] = {}
    for kind in LIMITS:
        results[kind] = cull(folder(project_path, kind), LIMITS[kind]).get("removed", [])
    return {"ok": True, "removed": results}


def count(project: Union[str, Path]) -> Dict[str, int]:
    """
    Count screenshot files in each folder of a project.
    """
    project_path = Path(project)
    counts: Dict[str, int] = {}
    for kind in LIMITS:
        p = folder(project_path, kind)
        if p.is_dir():
            counts[kind] = sum(
                1
                for q in p.iterdir()
                if q.is_file() and not q.is_symlink() and NAME_RE.match(q.name)
            )
        else:
            counts[kind] = 0
    return counts
