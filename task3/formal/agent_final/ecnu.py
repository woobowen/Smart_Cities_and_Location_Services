"""Isolated school client with one durable Lab 3 final-task ledger."""

from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import ssl
import sys
from urllib.error import HTTPError, URLError
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener
from zoneinfo import ZoneInfo

from task3.formal.model_selection.ecnu import NoRedirect, URL, key, response_fields

# Credits per 1M tokens, which also gives microcredits per token.
PEAK = {"ecnu-max": (600, 2400), "ecnu-plus": (160, 640)}
MAX_CREDITS = 10000
STATE = Path.home() / ".local" / "state" / "sc-lab3-agent-final-20261220"
STOP = {"AUTH", "QUOTA", "RATE_OR_QUOTA"}
PRIVATE_TEXT = re.compile(r"(?i)(?:/(?:home|mnt|tmp|var)/|[A-Z]:\\|"
                          r"[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?<![.\w])1[3-9]\d{9}(?![.\w]))")


def utc():
    return datetime.now(timezone.utc).isoformat()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def durable_json(path, row):
    scratch = path.with_suffix(".pending")
    with scratch.open("w", encoding="utf-8") as out:
        json.dump(row, out, ensure_ascii=False, allow_nan=False)
        out.flush()
        os.fsync(out.fileno())
    scratch.replace(path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def rows():
    result = []
    for path in sorted(STATE.glob("*-reserved.json")):
        settlement = path.with_name(path.name.replace("-reserved", "-settled"))
        result.append(json.loads((settlement if settlement.exists() else path).read_bytes()))
    return result


def request(body, secret):
    opener = build_opener(ProxyHandler({}), NoRedirect(),
                          HTTPSHandler(context=ssl.create_default_context()))
    req = Request(URL, data=body, headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + secret})
    try:
        with opener.open(req, timeout=50) as stream:
            raw = json.loads(stream.read(262144))
        reply = response_fields(raw, secret)
        public = [reply.get("content"), reply.get("returned_model"), reply.get("finish"),
                  json.dumps(reply.get("tool_calls"), ensure_ascii=False)]
        if any(PRIVATE_TEXT.search(item) for item in public if item):
            reply.update(status="REDACTED_RESPONSE", content=None, returned_model=None,
                         finish=None, tool_calls=[])
        token_usage = raw.get("usage") or {}
        cache = (token_usage.get("prompt_tokens_details") or {}).get("cached_tokens")
        if cache is None:
            cache = token_usage.get("prompt_cache_hit_tokens")
        if type(cache) is int and 0 <= cache <= reply["usage"].get("prompt_tokens", -1):
            reply["usage"]["cached_tokens"] = cache
        return reply
    except HTTPError as exc:
        status = exc.code
        if status == 429:
            detail = exc.read(8192).decode(errors="replace").lower()
            if re.search(r"quota|balance|额度|余额|credits", detail):
                kind = "QUOTA"
            elif re.search(r"concurren|并发|retry", detail):
                kind = "CONCURRENCY"
            else:
                kind = "RATE_OR_QUOTA"
        else:
            kind = {400: "REQUEST_PROTOCOL", 401: "AUTH", 402: "QUOTA", 403: "AUTH",
                    404: "ENDPOINT_OR_MODEL"}.get(status, "SERVICE" if status >= 500 else "HTTP")
        return {"status": kind, "http_status": status}
    except (URLError, TimeoutError, OSError) as exc:
        reason = exc.reason if isinstance(exc, URLError) else exc
        return {"status": "TIMEOUT" if isinstance(reason, TimeoutError) else "NETWORK",
                "exception_type": type(reason).__name__}
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        return {"status": "RESPONSE_PROTOCOL", "http_status": 200}


def send(payload, label):
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    if PRIVATE_TEXT.search(body.decode()) or not re.fullmatch(r"[A-Za-z0-9_./-]{1,120}", label):
        return {"status": "OUTBOUND_POLICY"}
    model = payload["model"]
    peak_in, peak_out = PEAK[model]
    # One token per UTF-8 byte plus room for provider-side chat framing.
    input_upper = len(body) + 1024
    reserve = input_upper * peak_in + payload["max_tokens"] * peak_out
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (STATE / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        prior = rows()
        if any(row["status"] in STOP for row in prior):
            return {"status": "ACCOUNT_STOP"}
        if sum(row["budget_micros"] for row in prior) + reserve > MAX_CREDITS * 10**6:
            return {"status": "BUDGET_STOP"}
        try:
            secret = key()
        except (OSError, ValueError):
            return {"status": "KEY_MISSING_OR_UNSAFE"}
        reference = f"{len(prior) + 1:06d}"
        ts = utc()
        local = datetime.fromisoformat(ts).astimezone(ZoneInfo("Asia/Shanghai"))
        peak = local.weekday() < 5 and 8 <= local.hour < 22
        receipt = {"id": reference, "label": label, "utc": ts, "request_model": model,
                   "payload_sha256": digest(body), "input_bytes": len(body), "input_upper": input_upper,
                   "max_tokens": payload["max_tokens"], "reservation_micros": reserve,
                   "budget_micros": reserve, "period_micros": reserve if peak else reserve // 2,
                   "beijing_time": local.isoformat(), "peak": peak, "status": "PENDING"}
        durable_json(STATE / f"{reference}-reserved.json", receipt)
        reply = request(body, secret)
        usage = reply.get("usage", {})
        if {"prompt_tokens", "completion_tokens"} <= usage.keys():
            inputs, outputs = usage["prompt_tokens"], usage["completion_tokens"]
            cached = usage.get("cached_tokens", 0)
            receipt["budget_micros"] = inputs * peak_in + outputs * peak_out
            # Rates are multiples of ten for both models at peak.
            period = (inputs - cached) * peak_in + cached * (peak_in // 10) + outputs * peak_out
            receipt["period_micros"] = period if peak else period // 2
        report = {**receipt, **{k: v for k, v in reply.items() if k not in {"content", "tool_calls"}},
                  "response_sha256": digest(reply["content"].encode())
                  if isinstance(reply.get("content"), str) else None}
        durable_json(STATE / f"{reference}-settled.json", report)
        return {**report, **reply}


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] == ["--export"]:
        print(json.dumps(rows(), ensure_ascii=False, indent=2))
    elif not sys.argv[1:]:
        data = json.load(sys.stdin)
        print(json.dumps(send(data["payload"], data["label"]), ensure_ascii=False))
    else:
        raise SystemExit("Unknown argument")
