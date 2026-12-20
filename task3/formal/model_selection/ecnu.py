"""Isolated ECNU chat client. No environment credentials, proxies or redirects."""
import fcntl
import json
import os
from pathlib import Path
import re
import ssl
import stat
import sys
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.request import (build_opener, HTTPRedirectHandler, HTTPSHandler,
                            ProxyHandler, Request)

URL = "https://chat.ecnu.edu.cn/open/api/v1/chat/completions"
PEAK = {"ecnu-plus": (160, 640), "ecnu-max": (600, 2400)}
MAX_REQUESTS = 48
MAX_CREDITS = 200


def utc():
    return datetime.now(timezone.utc).isoformat()


def key():
    path = Path.home() / ".config/ecnu-llm/api_key"
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("KEY_PERMISSIONS")
        value = stream.read(8192).strip()
    if not re.fullmatch(r"[!-~]{1,4096}", value):
        raise ValueError("KEY_FORMAT")
    return value


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def response_fields(reply, secret):
    choice = reply["choices"][0]
    message = choice["message"]
    def public(value):
        if not isinstance(value, str):
            return None
        if secret in value or re.search(r"(?i)(bearer\s+\S+|sk-[a-z0-9_-]{16,})", value):
            raise ValueError("PRIVATE_RESPONSE")
        return value
    usage = {k: reply["usage"][k] for k in ("prompt_tokens", "completion_tokens", "total_tokens")
             if type((reply.get("usage") or {}).get(k)) is int
             and reply["usage"][k] >= 0}
    calls = []
    for item in message.get("tool_calls") or []:
        calls.append({"id": public(item["id"]), "type": public(item["type"]),
                      "function": {k: public(item["function"][k]) for k in ("name", "arguments")}})
    return {"status": "OK", "http_status": 200, "returned_model": public(reply.get("model")),
            "usage": usage, "finish": public(choice.get("finish_reason")),
            "content": public(message.get("content")),
            "tool_calls": calls}


def call(payload, secret):
    opener = build_opener(ProxyHandler({}), NoRedirect(), HTTPSHandler(context=ssl.create_default_context()))
    request = Request(URL, data=json.dumps(payload, ensure_ascii=False).encode(),
                      headers={"Content-Type": "application/json", "Authorization": "Bearer " + secret})
    started = time.monotonic()
    try:
        with opener.open(request, timeout=50) as response:
            body = json.loads(response.read(262144))
        result = response_fields(body, secret)
    except HTTPError as exc:
        status = exc.code
        if status == 429:
            details = exc.read(8192).decode(errors="replace").lower()
            kind = ("QUOTA" if re.search(r"quota|balance|额度|余额|credits", details)
                    else "CONCURRENCY" if re.search(r"concurren|并发|retry", details)
                    else "RATE_OR_QUOTA")
        else:
            kind = ({401: "AUTH", 403: "AUTH", 400: "REQUEST_PROTOCOL", 404: "ENDPOINT_OR_MODEL",
                     402: "QUOTA"}.get(status, "SERVICE" if status >= 500 else "HTTP"))
        result = {"status": kind, "http_status": status}
    except (URLError, TimeoutError, OSError) as exc:
        reason = exc.reason if isinstance(exc, URLError) else exc
        result = {"status": "TIMEOUT" if isinstance(reason, TimeoutError) else "NETWORK",
                  "exception_type": type(reason).__name__}
    except (ValueError, KeyError, TypeError, IndexError):
        result = {"status": "RESPONSE_PROTOCOL", "http_status": 200}
    return {**result, "seconds": round(time.monotonic() - started, 4)}


def send(payload, ledger, label):
    model = payload["model"]
    peak_in, peak_out = PEAK[model]
    input_bytes = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    budget_estimate = ((input_bytes + 512) * peak_in + payload["max_tokens"] * peak_out) / 1e6
    ledger.mkdir(mode=0o700, exist_ok=True)
    with (ledger / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        reservations = sorted(ledger.glob("*-sent.json"))
        used = 0
        for plan in reservations:
            result = plan.with_name(plan.name.replace("-sent", "-result"))
            entry = json.loads((result if result.exists() else plan).read_text())
            if entry.get("status") in {"AUTH", "QUOTA", "RATE_OR_QUOTA"}:
                return {"status": "ACCOUNT_STOP"}
            used += entry["budget_credits"]
        if len(reservations) >= MAX_REQUESTS or used + budget_estimate > MAX_CREDITS:
            return {"status": "BUDGET_STOP"}
        try:
            secret = key()
        except (OSError, ValueError):
            return {"status": "KEY_MISSING_OR_UNSAFE"}
        reference = f"{len(reservations) + 1:02}"
        receipt = {"id": reference, "label": label, "utc": utc(), "request_model": model,
                   "budget_credits": budget_estimate, "input_bytes": input_bytes,
                   "max_tokens": payload["max_tokens"]}
        (ledger / f"{reference}-sent.json").write_text(json.dumps(receipt))
        reply = call(payload, secret)
        usage = reply.get("usage", {})
        if {"prompt_tokens", "completion_tokens"} <= usage.keys():
            receipt["budget_credits"] = (usage["prompt_tokens"] * peak_in
                                         + usage["completion_tokens"] * peak_out) / 1e6
        report = {**receipt, **{k: v for k, v in reply.items() if k not in {"content", "tool_calls"}}}
        (ledger / f"{reference}-result.json").write_text(json.dumps(report))
        return {**reply, **receipt}


if __name__ == "__main__":
    # The parent only passes an allowlisted request, label and ledger. The key stays here.
    os.umask(0o077)
    data = json.load(sys.stdin)
    print(json.dumps(send(data["payload"], Path(data["ledger"]), data["label"]), ensure_ascii=False))
