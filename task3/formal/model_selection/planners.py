"""Common text-JSON and synthetic tool-call probes."""
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter

MAX_TOKENS = 700
PARAMS = {"temperature": 0, "max_tokens": MAX_TOKENS, "stream": False}
JSON_OBJECT = {"type": "json_object"}


def cloud(model, messages, ledger, label, **extra):
    request = {"model": model, "messages": messages, **PARAMS,
               "thinking": {"type": "disabled"}, **extra}
    proc = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("ecnu.py"))],
        input=json.dumps({"payload": request, "ledger": str(ledger), "label": label}, ensure_ascii=False),
        capture_output=True, encoding="utf-8", check=False, timeout=65,
        env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})
    return json.loads(proc.stdout) if proc.returncode == 0 else {"status": "CLIENT_PROCESS_ERROR"}


class Local:
    def __init__(self, path):
        from task3.formal.react_agent_student import LocalPlanner

        started = perf_counter()
        pinned = LocalPlanner(path, threads=4)
        self.llama = pinned.model
        self.config = {**pinned.config, "max_new_tokens": MAX_TOKENS, "grammar": None}
        self.load_seconds = round(perf_counter() - started, 4)

    def __call__(self, messages, response_format=None):
        started = perf_counter()
        result = self.llama.create_chat_completion(
            messages=messages, max_tokens=MAX_TOKENS, temperature=0, top_k=1,
            repeat_penalty=1, seed=42, response_format=response_format)
        choice = result["choices"][0]
        return {"status": "OK", "returned_model": "Qwen2.5-1.5B-Instruct Q4_K_M",
                "usage": result.get("usage"), "finish": choice["finish_reason"],
                "content": choice["message"]["content"], "tool_calls": [],
                "seconds": round(perf_counter() - started, 4)}


TOOL = {"type": "function", "function": {
    "name": "lookup_card", "description": "读取合成卡片的颜色",
    "parameters": {"type": "object", "properties": {"card": {"type": "string"}},
                   "required": ["card"], "additionalProperties": False}}}
CARD_QUESTION = "查卡片 A1 的颜色，查到后用一句简单中文回答。"
CARD_ACTION = {"action": "lookup_card", "arguments": {"card": "A1"}}


def smoke(generate, native=False):
    rules = ("先调用 lookup_card；用工具回执回答。"
             if native else '每步只输出一个 JSON。查卡片用 {"action":"lookup_card","arguments":{"card":"卡号"}}，'
             '用回执回答 {"final":{"note":"中文一句话"}}。')
    messages = [{"role": "system", "content": rules}, {"role": "user", "content": CARD_QUESTION}]
    steps = []
    for turn in range(1, 3):
        options = {"tools": [TOOL], "tool_choice": "auto", "max_tokens": 180} if native else {}
        reply = generate(messages, turn, **options)
        row = {"messages": messages, "options": options, "reply": reply}
        steps.append(row)
        if reply["status"] != "OK" or turn == 2:
            break
        try:
            if native:
                call, = reply["tool_calls"]
                fn = call["function"]
                action = {"action": fn["name"], "arguments": json.loads(fn["arguments"])}
            else:
                action = json.loads(reply["content"])
        except (ValueError, KeyError, TypeError):
            row["validation"] = "INVALID_ACTION"
            break
        row["action"] = action
        if action != CARD_ACTION:
            row["validation"] = "WRONG_ACTION"
            break
        result = json.dumps({"card": "A1", "color": "绿色"}, ensure_ascii=False)
        row["observation"] = result
        if native:
            messages = [*messages, {"role": "assistant", "content": reply["content"],
                                    "tool_calls": reply["tool_calls"]},
                        {"role": "tool", "tool_call_id": call["id"], "content": result}]
        else:
            messages = [*messages, {"role": "assistant", "content": reply["content"]},
                        {"role": "user", "content": "工具回执：" + result}]
    return steps
