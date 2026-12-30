"""
Utilities to determine model context size that fits on the GPU.
"""

CONTEXTS = (4096, 8192, 16384, 24576, 32768, 49152, 65536, 98304, 131072)
MARGIN = 512 * 1024**2  # 512 MiB


def on_gpu(info):
    """Return True when a model is fully on the GPU: size > 0 and vram >= size."""
    if not isinstance(info, dict):
        return False
    size = info.get("size", 0)
    vram = info.get("vram", 0)
    return size > 0 and vram >= size


def measure(name, load, loaded, unload, contexts=CONTEXTS):
    """
    Load the model with each context size, check VRAM usage, unload, and return
    the best fitting context that is 100% on the GPU.
    """
    tried = []
    best = None

    for ctx in contexts:
        # Load the model
        try:
            load(name, ctx)
        except Exception as e:
            try:
                unload(name)
            except Exception:
                pass
            return {
                "ok": False,
                "reason": f"measuring {name} failed at {ctx} tokens: {e}",
            }

        # Get loaded info
        try:
            info = loaded().get(name)
        except Exception as e:
            try:
                unload(name)
            except Exception:
                pass
            return {
                "ok": False,
                "reason": f"measuring {name} failed at {ctx} tokens: {e}",
            }

        if info is None:
            record = {
                "ctx": ctx,
                "size": 0,
                "vram": 0,
                "on_gpu": False,
                "reason": "was not loaded",
            }
            tried.append(record)
            try:
                unload(name)
            except Exception:
                pass
            break

        size = info.get("size", 0)
        vram = info.get("vram", 0)
        on_gpu_flag = on_gpu(info)
        pct = vram * 100 // size if size > 0 else 0
        record = {"ctx": ctx, "size": size, "vram": vram, "on_gpu": on_gpu_flag}
        tried.append(record)

        try:
            unload(name)
        except Exception:
            pass

        if on_gpu_flag:
            best = ctx
            continue
        else:
            break

    # Build the 'say' message
    if best is not None:
        say = f"{name} fits 100% on the GPU up to {best} tokens of context"
        for rec in tried:
            if not rec["on_gpu"]:
                next_ctx = rec["ctx"]
                next_pct = rec["vram"] * 100 // rec["size"] if rec["size"] > 0 else 0
                say += f"; at {next_ctx} only {next_pct}% is on the GPU"
                break
    else:
        pct = tried[0]["vram"] * 100 // tried[0]["size"] if tried[0]["size"] > 0 else 0
        say = f"{name} doesn't fit 100% on the GPU even at {tried[0]['ctx']} tokens ({pct}% on the GPU)"

    return {"ok": True, "best": best, "tried": tried, "say": say}


def pair_fits(free_vram, a, b):
    """
    Determine if two models can share the GPU, considering measured sizes
    and a fixed margin.
    """
    if not isinstance(free_vram, int) or free_vram <= 0:
        return {"ok": False, "reason": "free_vram must be a positive integer"}

    if not isinstance(a, dict):
        return {"ok": False, "reason": "a must be a dict"}
    if not isinstance(b, dict):
        return {"ok": False, "reason": "b must be a dict"}

    for obj, key in [(a, "a"), (b, "b")]:
        if not isinstance(obj.get("size"), int) or obj["size"] <= 0:
            return {"ok": False, "reason": f"{key} size must be a positive integer"}
        if not isinstance(obj.get("name"), str):
            return {"ok": False, "reason": f"{key} name must be a string"}

    total_needed = a["size"] + b["size"] + MARGIN
    fits = total_needed <= free_vram

    def giB(x):
        return f"{x / (1024**3):.1f}"

    margin_gib = giB(MARGIN)
    total_gib = giB(total_needed)
    free_gib = giB(free_vram)

    fit_text = "fits" if fits else "doesn't fit"

    say = (
        f"{a['name']} {giB(a['size'])} GiB + "
        f"{b['name']} {giB(b['size'])} GiB + "
        f"{margin_gib} GiB margin = {total_gib} GiB of {free_gib} GiB free: {fit_text}"
    )
    if a["name"] == b["name"]:
        say += " (counted twice: sharing one loaded copy is not measured)"

    return {"ok": True, "fits": fits, "say": say}
