"""Small client for an Ollama server. Every call takes the server it talks to (`host`).

On this machine there are two: the GPU one (:11434) and the CPU-only one (:11435, ollama-cpu.service). Both serve the
same model folder, so a model downloaded or created on one is listed on both; what differs is which one has it loaded
(and so where it runs). A LAN peer's Ollama is reached the same way, with its address as `host`.

Proxies from the environment are never used (requests go straight to the host).
"""
import json
import shutil
import subprocess
import urllib.request

GPU = "http://127.0.0.1:11434"
CPU = "http://127.0.0.1:11435"

_open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open


def _req(host, path, body=None, timeout=60):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(host + path, data, {"Content-Type": "application/json"},
                                 method="GET" if body is None else "POST")
    return _open(req, timeout=timeout)


def _json(host, path, body=None, timeout=60):
    with _req(host, path, body, timeout) as r:
        return json.load(r)


def _stream(host, path, body, timeout):
    """Yields each JSON line of a streamed reply; raises on an {"error": ...} line."""
    with _req(host, path, body, timeout) as r:
        for line in r:
            if not line.strip():
                continue
            e = json.loads(line)
            if "error" in e:
                raise RuntimeError(e["error"])
            yield e


def up(host):
    try:
        _json(host, "/api/version", timeout=3)
        return True
    except Exception:
        return False


def models(host=GPU):
    """[{name, size, family, params, quant}] of everything downloaded."""
    out = []
    for m in _json(host, "/api/tags").get("models", []):
        d = m.get("details") or {}
        out.append({"name": m["name"], "size": m.get("size", 0), "family": d.get("family", ""),
                    "params": d.get("parameter_size", ""), "quant": d.get("quantization_level", "")})
    return sorted(out, key=lambda m: m["name"])


def loaded(host):
    """{name: {size, vram, ctx}} of the models this Ollama has in memory ({} if it's down)."""
    try:
        ps = _json(host, "/api/ps", timeout=5).get("models", [])
    except Exception:
        return {}
    return {m["name"]: {"size": m.get("size", 0), "vram": m.get("size_vram", 0), "ctx": m.get("context_length", 0)}
            for m in ps}


def pull(name, progress, host=GPU):
    """Downloads a model; progress(status, done_bytes, total_bytes) is called as it goes. Raises on error."""
    for e in _stream(host, "/api/pull", {"model": name, "stream": True}, 3600):
        progress(e.get("status", ""), e.get("completed", 0), e.get("total", 0))


def create(name, base, params, progress=lambda s: None, host=GPU):
    """Makes `name` from `base` with Modelfile parameters (e.g. {"num_ctx": 65536, "num_gpu": 0})."""
    for e in _stream(host, "/api/create", {"model": name, "from": base, "parameters": params, "stream": True}, 1800):
        progress(e.get("status", ""))


def show(name, host=GPU):
    return _json(host, "/api/show", {"model": name})


def params_of(name, host=GPU):
    """The Modelfile PARAMETER lines of a model as {key: value} (num_ctx, num_gpu, ...)."""
    out = {}
    for line in (show(name, host).get("parameters") or "").splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            out[parts[0]] = parts[1].strip().strip('"')
    return out


def load(host, name, ctx=None):
    body = {"model": name, "prompt": "", "keep_alive": "15m", "stream": False}
    if ctx:
        body["options"] = {"num_ctx": ctx}
    _json(host, "/api/generate", body, timeout=900)


def unload(host, name):
    _json(host, "/api/generate", {"model": name, "prompt": "", "keep_alive": 0, "stream": False}, timeout=60)


def delete(name, host=GPU):
    data = json.dumps({"model": name}).encode()
    req = urllib.request.Request(host + "/api/delete", data, {"Content-Type": "application/json"}, method="DELETE")
    _open(req, timeout=60).close()


def gpu_memory():
    """(used_mib, total_mib) from nvidia-smi, or None."""
    if not shutil.which("nvidia-smi"):
        return None
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5).stdout.split(",")
        return int(out[0]), int(out[1])
    except Exception:
        return None


def ram_available_gib():
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) / 1048576
    except Exception:
        pass
    return None
