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
) -> Callable[[List[Dict[str, Any]], List[Dict[str, Any]]], Dict[str, Any]]:
    """
    Return a chat function that calls the model at *base_url*.

    :param model: name of the model (must be a non-empty string)
    :param base_url: base address of the model server
    :param timeout: timeout in seconds for the HTTP request
    :param opener: callable used to perform the request (default urllib.request.urlopen)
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
                msg = err_obj.get("error", {}).get("message")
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

    return chat
