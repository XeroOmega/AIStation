"""M23 step 2: the runner's real model call: chat(messages, tool_specs) against AIStation's OpenAI-style address
(M20, every machine's models), no streaming; every failure is a ChatFailed with a plain reason. Written by gpt-oss-20b against Claude's fixed tests (2026-12-30, round 4), reviewed and fixed by Claude."""

import json
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List

BASE = "http://127.0.0.1:11502/v1"


class ChatFailed(RuntimeError):
    """Raised when a model call fails for any reason."""
    pass


def make_chat(
    model: str,
    base_url: str = BASE,
    timeout: int = 600,
    opener: Callable = urllib.request.urlopen,
    retries: int = 2,
    num_ctx: int | None = None,
) -> Callable[[List[Dict[str, Any]], List[Dict[str, Any]]], Dict[str, Any]]:
    """
    Return a chat function that calls the model at *base_url*.

    :param model: name of the model (must be a non-empty string)
    :param base_url: base address of the model server
    :param timeout: timeout in seconds for the HTTP request
    :param opener: callable used to perform the request (default urllib.request.urlopen)
    :param num_ctx: the context the model gets (an Ollama base_url only, e.g. http://127.0.0.1:11434/v1): the call then
        goes to Ollama's own /api/chat, which takes it (its OpenAI-style /v1 can't, and a machine's default can be
        small: 2026-12-30, qwen3.5:9b on a 12 GB machine: "the prompt is longer than the context length")
    :raises ValueError: if *model* is not a non-empty string
    """
    if not isinstance(model, str) or not model:
        raise ValueError("model must be a non-empty string")

    def chat(messages: List[Dict[str, Any]], tool_specs: List[Dict[str, Any]]) -> Dict[str, Any]:
        """One model call; a reply the server could not parse as a tool call (the model wrote a broken one: Ollama
        answers 500 "error parsing tool call") is asked again, up to `retries` more times: the model samples anew."""
        for left in range(retries, -1, -1):
            try:
                return _once(messages, tool_specs)
            except ChatFailed as e:
                if left == 0 or "error parsing tool call" not in str(e):
                    raise

    def _once(messages: List[Dict[str, Any]], tool_specs: List[Dict[str, Any]]) -> Dict[str, Any]:
        if num_ctx:
            return _native(messages, tool_specs)
        url = base_url.rstrip("/") + "/chat/completions"
        payload: Dict[str, Any] = {"model": model, "messages": messages, "stream": False}
        if tool_specs:
            payload["tools"] = tool_specs
        data_bytes = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data_bytes,
            method="POST",
            headers={"Content-Type": "application/json"},
        )

        try:
            resp = opener(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            body = e.read()
            try:
                err_obj = json.loads(body)
                err = err_obj.get("error") if isinstance(err_obj, dict) else None
                msg = err.get("message") if isinstance(err, dict) else err if isinstance(err, str) else None
                if msg is None:
                    msg = body.decode("utf-8", errors="ignore")[:300]
            except Exception:
                msg = body.decode("utf-8", errors="ignore")[:300]
            raise ChatFailed(f"the model server answered {e.code}: {msg}") from None
        except TimeoutError:
            raise ChatFailed(f"the model server did not answer within {timeout} s") from None
        except urllib.error.URLError as e:
            url_used = base_url.rstrip("/")
            raise ChatFailed(f"can't reach the model server at {url_used}: {e.reason}") from None
        except Exception as e:
            raise ChatFailed(f"the model call could not be made: {e}") from None

        try:
            with resp as resp:
                body_bytes = resp.read()
        except Exception:
            raise ChatFailed("the model server's answer could not be read") from None

        try:
            ans = json.loads(body_bytes)
        except Exception:
            raise ChatFailed("the model server's answer could not be read") from None

        if not isinstance(ans, dict):
            raise ChatFailed("the model server's answer could not be read")

        choices = ans.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ChatFailed("the model server's answer could not be read")

        msg_obj = choices[0].get("message") if isinstance(choices[0], dict) else None
        if not isinstance(msg_obj, dict):
            raise ChatFailed("the model server's answer could not be read")

        result: Dict[str, Any] = {"role": "assistant", "content": msg_obj.get("content")}

        tool_calls = msg_obj.get("tool_calls")
        if isinstance(tool_calls, list) and tool_calls:
            new_tool_calls: List[Dict[str, Any]] = []
            for tc in tool_calls:
                new_tc = dict(tc)
                func = new_tc.get("function")
                if isinstance(func, dict):
                    args = func.get("arguments")
                    if isinstance(args, dict):
                        func["arguments"] = json.dumps(args)
                new_tool_calls.append(new_tc)
            result["tool_calls"] = new_tool_calls

        usage = ans.get("usage")
        if isinstance(usage, dict):
            result["usage"] = usage

        return result

    def _native(messages: List[Dict[str, Any]], tool_specs: List[Dict[str, Any]]) -> Dict[str, Any]:
        """The same call through Ollama's /api/chat with options.num_ctx; the answer in the OpenAI shape."""
        root = base_url.rstrip("/")
        root = root[:-3] if root.endswith("/v1") else root
        msgs = []
        for m in messages:                       # Ollama's own API wants tool-call arguments as objects
            m = dict(m)
            if m.get("tool_calls"):
                calls = []
                for tc in m["tool_calls"]:
                    tc = json.loads(json.dumps(tc))
                    fn = tc.get("function") if isinstance(tc, dict) else None
                    if isinstance(fn, dict) and isinstance(fn.get("arguments"), str):
                        try:
                            fn["arguments"] = json.loads(fn["arguments"])
                        except ValueError:
                            fn["arguments"] = {}
                    calls.append(tc)
                m["tool_calls"] = calls
            msgs.append(m)
        payload: Dict[str, Any] = {"model": model, "messages": msgs, "stream": False,
                                   "options": {"num_ctx": int(num_ctx)}}
        if tool_specs:
            payload["tools"] = tool_specs
        req = urllib.request.Request(root + "/api/chat", data=json.dumps(payload).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json"})
        ans = _send(req, root)
        msg_obj = ans.get("message")
        if not isinstance(msg_obj, dict):
            raise ChatFailed("the model server's answer could not be read")
        result: Dict[str, Any] = {"role": "assistant", "content": msg_obj.get("content")}
        calls = msg_obj.get("tool_calls")
        if isinstance(calls, list) and calls:
            out = []
            for i, tc in enumerate(calls):
                fn = dict(tc.get("function") or {}) if isinstance(tc, dict) else {}
                if not isinstance(fn.get("arguments"), str):
                    fn["arguments"] = json.dumps(fn.get("arguments") or {})
                out.append({"id": (tc.get("id") if isinstance(tc, dict) else None) or f"call_{i}",
                            "type": "function", "function": fn})
            result["tool_calls"] = out
        n = [ans.get(k) for k in ("prompt_eval_count", "eval_count")]
        if all(isinstance(x, int) for x in n):
            result["usage"] = {"prompt_tokens": n[0], "completion_tokens": n[1], "total_tokens": n[0] + n[1]}
        return result

    def _send(req, shown):
        try:
            resp = opener(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            body = e.read()
            try:
                err = json.loads(body).get("error")
                msg = err.get("message") if isinstance(err, dict) else err
            except Exception:
                msg = None
            raise ChatFailed(f"the model server answered {e.code}: "
                             f"{msg or body.decode('utf-8', errors='ignore')[:300]}") from None
        except TimeoutError:
            raise ChatFailed(f"the model server did not answer within {timeout} s") from None
        except urllib.error.URLError as e:
            raise ChatFailed(f"can't reach the model server at {shown}: {e.reason}") from None
        except Exception as e:
            raise ChatFailed(f"the model call could not be made: {e}") from None
        try:
            with resp as r:
                ans = json.loads(r.read())
        except Exception:
            raise ChatFailed("the model server's answer could not be read") from None
        if not isinstance(ans, dict):
            raise ChatFailed("the model server's answer could not be read")
        return ans

    return chat
