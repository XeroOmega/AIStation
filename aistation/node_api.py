"""Client for an aistationd node (this machine or a LAN peer). Signed requests, LAN addresses only, no proxies."""
import hashlib
import json
import os
import pathlib
import urllib.error
import urllib.request

from . import lan

_open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open


class NodeError(RuntimeError):
    def __init__(self, code, text):
        super().__init__(f"{text} (HTTP {code})" if code else text)
        self.code = code


class NodeClient:
    def __init__(self, host, port=lan.PORT, secret=None):
        self.host, self.port = host, port
        self.secret = secret if secret is not None else lan.load_secret()

    def _url(self, path):
        addr = lan.resolve_lan(self.host)          # refuses a public address before anything is sent
        if ":" in addr:
            addr = f"[{addr}]"
        return f"http://{addr}:{self.port}{path}"

    def _call(self, method, path, body=None, timeout=15, signed=True):
        data = b"" if body is None else json.dumps(body).encode()
        headers = {"Content-Type": "application/json"}
        if signed:
            headers.update(lan.sign(self.secret, method, path, data))
        req = urllib.request.Request(self._url(path), data or None, headers, method=method)
        try:
            with _open(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            try:
                text = json.load(e).get("error", e.reason)
            except Exception:
                text = e.reason
            raise NodeError(e.code, text) from None
        except (urllib.error.URLError, OSError) as e:
            raise NodeError(0, f"{self.host}:{self.port} didn't answer ({getattr(e, 'reason', e)})") from None

    def ping(self, timeout=3):
        """True if the node's daemon answers (no secret needed)."""
        try:
            return self._call("GET", "/v1/ping", timeout=timeout, signed=False).get("aistation") is not None
        except (NodeError, RuntimeError):
            return False

    def info(self):
        return self._call("GET", "/v1/info")

    def models(self):
        return self._call("GET", "/v1/models")

    def loaded(self):
        return self._call("GET", "/v1/loaded")

    def load(self, target, model, ctx=None):
        body = {"target": target, "model": model}
        if ctx:
            body["ctx"] = ctx
        return self._call("POST", "/v1/load", body, timeout=900)

    def unload(self, target, model):
        return self._call("POST", "/v1/unload", {"target": target, "model": model}, timeout=60)

    def power(self):
        return self._call("GET", "/v1/power")

    def lease(self, minutes, lease_id=None, note=""):
        body = {"minutes": minutes, "note": note}
        if lease_id:
            body["id"] = lease_id
        return self._call("POST", "/v1/lease", body)

    # ---------- jobs ----------
    def submit(self, jtype, params=None, dest=None, inputs=None):
        """inputs: {key: upload id} from upload()."""
        body = {"type": jtype, "params": params or {}}
        if dest:
            body["dest"] = dest
        if inputs:
            body["inputs"] = inputs
        return self._call("POST", "/v1/jobs/submit", body)

    def upload(self, path, timeout=60):
        """Sends a file for a job (any size, streamed); returns {upload, name, size, sha256}. The signed header
        carries its size + sha256, and the node keeps the file only if both match."""
        from .jobs import safe_name
        path = pathlib.Path(path)
        h, size = hashlib.sha256(), 0
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
                size += len(chunk)
        self._call("POST", "/v1/upload/check", {"size": size})      # a refusal (no room) comes back with its reason
        meta = json.dumps({"name": safe_name(path.name, "input"), "size": size, "sha256": h.hexdigest()})
        headers = {"Content-Type": "application/octet-stream", "Content-Length": str(size), "X-AIS-Upload": meta,
                   **lan.sign(self.secret, "POST", "/v1/upload", meta.encode())}
        try:
            with open(path, "rb") as f:
                req = urllib.request.Request(self._url("/v1/upload"), f, headers, method="POST")
                with _open(req, timeout=timeout) as r:
                    return json.load(r)
        except urllib.error.HTTPError as e:
            try:
                text = json.load(e).get("error", e.reason)
            except Exception:
                text = e.reason
            raise NodeError(e.code, text) from None
        except (urllib.error.URLError, OSError) as e:
            raise NodeError(0, f"sending {path.name} to {self.host} broke off ({getattr(e, 'reason', e)})") from None

    def jobs(self, limit=50):
        return self._call("POST", "/v1/jobs/list", {"limit": limit})

    def job(self, jid):
        return self._call("POST", "/v1/jobs/get", {"id": jid})

    def cancel(self, jid):
        return self._call("POST", "/v1/jobs/cancel", {"id": jid})

    # ---------- the hub ----------
    def ask(self, jtype, params=None, dest=None, inputs=None):
        """inputs: {key: upload id} of files sent to the hub with upload()."""
        body = {"type": jtype, "params": params or {}}
        if dest:
            body["dest"] = dest
        if inputs:
            body["inputs"] = inputs
        return self._call("POST", "/v1/hub/ask", body, timeout=60)

    def hub_jobs(self, limit=50):
        return self._call("POST", "/v1/hub/list", {"limit": limit})

    def hub_job(self, hid):
        return self._call("POST", "/v1/hub/get", {"id": hid})

    def profiles(self):
        return self._call("POST", "/v1/profiles/list", {})["profiles"]

    def put_profiles(self, items, commander=None):
        body = {"profiles": items}
        if commander:
            body["commander"] = commander               # a hub that has no commander yet learns it
        return self._call("POST", "/v1/profiles/put", body)

    def update_info(self):
        return self._call("POST", "/v1/update/info", {})

    def update_download(self, offer, folder):
        """The hub's release archive into `folder` (size + sha256 checked). Returns the path."""
        return self.download(None, {k: offer[k] for k in ("name", "size", "sha256")}, folder, timeout=120,
                             endpoint="/v1/update/file")

    def hub_can(self, types=None):
        return self._call("POST", "/v1/hub/can", {"types": types} if types else {}, timeout=60)["types"]

    def chat_stream(self, body):
        """POST /v1/chat, signed: the open reply (read it as it comes; use it in a `with`). ChatError if refused."""
        from .lanmodels import ChatError, WAIT_MAX_S
        data = json.dumps(body).encode()
        headers = {"Content-Type": "application/json", **lan.sign(self.secret, "POST", "/v1/chat", data)}
        req = urllib.request.Request(self._url("/v1/chat"), data, headers, method="POST")
        try:
            return _open(req, timeout=WAIT_MAX_S + 60)
        except urllib.error.HTTPError as e:
            try:
                err = json.load(e).get("error", e.reason)
                text = err.get("message") if isinstance(err, dict) else str(err)
            except Exception:
                text = str(e.reason)
            raise ChatError(e.code, text) from None
        except (urllib.error.URLError, OSError) as e:
            raise ChatError(502, f"{self.host}:{self.port} didn't answer ({getattr(e, 'reason', e)})") from None

    def work(self):
        return self._call("POST", "/v1/work", {})

    def work_stop(self):
        return self._call("POST", "/v1/work/stop", {})

    def update_poke(self):
        return self._call("POST", "/v1/update/poke", {}, timeout=5)

    def update_push(self, path, version, build, timeout=120):
        """Sends a local build to the hub (2027-01-01); returns the hub's new offer."""
        up = self.upload(path, timeout=timeout)
        return self._call("POST", "/v1/update/push", {"upload": up["upload"], "version": version, "build": build},
                          timeout=timeout)

    def update_now(self):
        return self._call("POST", "/v1/update/now", {})

    def hub_cancel(self, hid):
        return self._call("POST", "/v1/hub/cancel", {"id": hid})

    def download(self, jid, output, folder, name=None, timeout=60, endpoint="/v1/jobs/file"):
        """Streams result `output` ({name, size, sha256} from the job) into `folder` as `name` (or its own name),
        never overwriting: an existing name gets -1, -2, ... Checks size + sha256. Returns the saved path.
        endpoint: /v1/jobs/file (a node's job) or /v1/hub/file (a hub request)."""
        folder = pathlib.Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        path = _free_name(folder / (name or output["name"]))
        part = path.with_name(path.name + ".part")
        data = json.dumps({"id": jid, "name": output["name"]}).encode()
        headers = {"Content-Type": "application/json", **lan.sign(self.secret, "POST", endpoint, data)}
        req = urllib.request.Request(self._url(endpoint), data, headers, method="POST")
        h, got = hashlib.sha256(), 0
        try:
            with _open(req, timeout=timeout) as r, open(part, "xb") as f:
                for chunk in iter(lambda: r.read(1 << 20), b""):
                    h.update(chunk)
                    f.write(chunk)
                    got += len(chunk)
        except urllib.error.HTTPError as e:
            part.unlink(missing_ok=True)
            try:
                text = json.load(e).get("error", e.reason)
            except Exception:
                text = e.reason
            raise NodeError(e.code, text) from None
        except (urllib.error.URLError, OSError) as e:
            part.unlink(missing_ok=True)
            raise NodeError(0, f"download of {output['name']} from {self.host} broke off "
                               f"({getattr(e, 'reason', e)})") from None
        if got != output.get("size") or h.hexdigest() != output.get("sha256"):
            part.unlink(missing_ok=True)
            raise NodeError(0, f"{output['name']} arrived damaged ({got} of {output.get('size')} bytes or a wrong "
                               f"checksum); nothing was saved")
        try:
            os.link(part, path)                    # fails if the name was taken meanwhile: never overwrite
        except FileExistsError:
            path = _free_name(path)
            os.link(part, path)
        part.unlink()
        return path


def _free_name(path):
    """path, or path-1.ext, path-2.ext, ... whichever doesn't exist yet."""
    if not path.exists() and not path.with_name(path.name + ".part").exists():
        return path
    for i in range(1, 10000):
        p = path.with_name(f"{path.stem}-{i}{path.suffix}")
        if not p.exists() and not p.with_name(p.name + ".part").exists():
            return p
    raise NodeError(0, f"too many files named like {path.name}")
