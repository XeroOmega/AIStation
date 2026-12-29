"""A tiny in-memory Ollama for the tests (only the endpoints AIStation uses). Listens on 127.0.0.1, a free port."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeOllama:
    def __init__(self):
        self.models = {"gemma4:12b": {"size": 8_000_000_000, "parameters": "num_ctx 32768"}}
        self.loaded = {}          # name -> ctx
        self.calls = []           # (method, path, body)
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _body(self):
                n = int(self.headers.get("Content-Length") or 0)
                return json.loads(self.rfile.read(n)) if n else None

            def _send(self, obj, code=200, lines=None):
                data = (b"".join(json.dumps(x).encode() + b"\n" for x in lines) if lines is not None
                        else json.dumps(obj).encode())
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                fake.calls.append(("GET", self.path, None))
                if self.path == "/api/version":
                    return self._send({"version": "fake"})
                if self.path == "/api/tags":
                    return self._send({"models": [{"name": n, "size": m["size"], "details": {}}
                                                  for n, m in fake.models.items()]})
                if self.path == "/api/ps":
                    return self._send({"models": [{"name": n, "size": 100, "size_vram": 100, "context_length": c}
                                                  for n, c in fake.loaded.items()]})
                self._send({"error": "not found"}, 404)

            def do_POST(self):
                b = self._body()
                fake.calls.append(("POST", self.path, b))
                if self.path == "/api/generate":
                    if b.get("keep_alive") == 0:
                        fake.loaded.pop(b["model"], None)
                    else:
                        fake.loaded[b["model"]] = (b.get("options") or {}).get("num_ctx", 4096)
                    return self._send({"done": True})
                if self.path == "/api/pull":
                    if b["model"] == "bad":
                        return self._send(None, lines=[{"status": "pulling"}, {"error": "file does not exist"}])
                    fake.models[b["model"]] = {"size": 1, "parameters": ""}
                    return self._send(None, lines=[{"status": "pulling", "completed": 1, "total": 2},
                                                   {"status": "success"}])
                if self.path == "/api/create":
                    p = "\n".join(f"{k} {v}" for k, v in b["parameters"].items())
                    fake.models[b["model"]] = {"size": 1, "parameters": p}
                    return self._send(None, lines=[{"status": "success"}])
                if self.path == "/api/chat":                     # native chat, streamed (story jobs)
                    if b.get("model") not in fake.models:
                        return self._send({"error": f"model '{b.get('model')}' not found"}, 404)
                    words = ("Once upon a time " + b["messages"][-1]["content"]).split(" ")
                    lines = [{"message": {"role": "assistant", "thinking": "planning"}, "done": False}]
                    lines += [{"message": {"role": "assistant", "content": w + " "}, "done": False} for w in words]
                    return self._send(None, lines=lines + [{"message": {"role": "assistant", "content": ""},
                                                            "done": True}])
                if self.path == "/v1/chat/completions":         # the OpenAI-style chat (M20)
                    if b.get("model") not in fake.models:
                        return self._send({"error": {"message": f"model {b.get('model')!r} not found"}}, 404)
                    text = "echo: " + b["messages"][-1]["content"]
                    if not b.get("stream"):
                        return self._send({"object": "chat.completion", "model": b["model"],
                                           "choices": [{"index": 0, "message": {"role": "assistant",
                                                                                "content": text}}]})
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    for word in text.split(" "):
                        chunk = {"object": "chat.completion.chunk", "choices": [{"index": 0, "delta": {
                            "content": word + " "}}]}
                        self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.close_connection = True
                    return
                if self.path == "/api/show":
                    m = fake.models.get(b["model"])
                    return self._send({"parameters": m["parameters"]} if m else {"error": "not found"},
                                      200 if m else 404)
                self._send({"error": "method not allowed"}, 405)   # like Ollama: /api/delete is DELETE only

            def do_DELETE(self):
                b = self._body()
                fake.calls.append(("DELETE", self.path, b))
                if self.path == "/api/delete" and fake.models.pop(b["model"], None) is not None:
                    return self._send({})
                self._send({"error": "not found"}, 404)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
