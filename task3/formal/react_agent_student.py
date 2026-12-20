"""Offline student forecasting agent and the sole authorized H.42 cold-start entry."""

from __future__ import annotations

import fcntl
import hashlib
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from numbers import Integral
from pathlib import Path

import numpy as np

from task3.cpu.react_agent_student import (
    FIRST, SIGNATURES, StudentReActAgent as DevelopmentAgent, digest, normalized,
    require, slot, stamp, strict,
)


def hash_file(path):
    with Path(path).open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def utc():
    return datetime.now(timezone.utc).isoformat()


def save_json(path, value):
    path = Path(path)
    with path.with_suffix(".tmp").open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        stream.write("\n")
    path.with_suffix(".tmp").replace(path)


class ModelRegistry:
    """Register the result of the student's single H fit. Serve hot status by artifact identity."""

    def __init__(self, run_root, fit_h=None, expected_input=None, *, retry_checkpoint=False,
                 frozen=None):
        self.root = Path(run_root)
        self.fit_h = fit_h
        self.expected_input = expected_input
        self.retry_checkpoint = retry_checkpoint
        self.frozen = frozen
        if fit_h is not None:
            require(frozen is None and isinstance(expected_input, str) and expected_input,
                    "COLD_AUTHORITY")

    def artifact_hashes(self, model_name):
        run = self.root / model_name
        return {name: hash_file(run / name) for name in ("best.pt", "val.npz")}

    def train_model(self, model_name, epochs=None):
        require(model_name in ("H", "SE") and (epochs is None or type(epochs) is int and epochs == 60),
                "CONTRACT")
        run = self.root / model_name
        receipt = run / "student_fit.json"
        if self.frozen is not None:
            record = self.frozen.get(model_name)
            if record is None:
                return {"status": "NOT_READY"}
            try:
                require(record["files"] == self.artifact_hashes(model_name), "REGISTRY_CONFLICT")
                if model_name == "H":
                    original = json.loads(receipt.read_text(encoding="utf-8"))
                    require(original["files"] == record["files"] and original["fit_count"] == 1,
                            "REGISTRY_CONFLICT")
            except (ValueError, KeyError, OSError):
                return {"status": "INVALID_ARTIFACT"}
            return {"status": "OK", "mode": "FROZEN_HOT", "model": model_name,
                    "version": record["files"]["best.pt"], "new_fit": False}

        if model_name != "H":
            return {"status": "NOT_READY"}
        if self.fit_h is None and not receipt.exists():
            return {"status": "NOT_READY"}
        run.mkdir(parents=True, exist_ok=True)
        with (run / ".student.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {"status": "TRAINING_IN_PROGRESS"}
            if receipt.exists():
                try:
                    record = json.loads(receipt.read_text(encoding="utf-8"))
                    require(record["files"] == self.artifact_hashes(model_name)
                            and record["input"] == self.expected_input
                            and record["model"] == "H" and record["seed"] == 42
                            and record["fit_count"] == 1, "REGISTRY_CONFLICT")
                except (ValueError, KeyError, OSError):
                    return {"status": "INVALID_ARTIFACT"}
                return {"status": "OK", "mode": "HOT", "model": "H", "new_fit": False,
                        "version": record["files"]["best.pt"], "metrics": record["metrics"]}
            if self.fit_h is None:
                return {"status": "NOT_READY"}
            attempt = run / "student_fit_started.json"
            if attempt.exists():
                original = json.loads(attempt.read_text(encoding="utf-8"))
                require(self.retry_checkpoint and original["input"] == self.expected_input,
                        "UNRECEIPTED_TRAINING")
            else:
                require(not (run / "best.pt").exists() and not (run / "val.npz").exists(),
                        "UNRECEIPTED_TRAINING")
                save_json(attempt, {"started": utc(), "input": self.expected_input, "seed": 42})
            started = time.monotonic()
            metrics = self.fit_h()
            require(isinstance(metrics, dict), "TRAINER_RECEIPT")
            record = {"model": "H", "seed": 42, "input": self.expected_input, "fit_count": 1,
                      "files": self.artifact_hashes("H"), "finished": utc(),
                      "student_elapsed_s": time.monotonic() - started, "metrics": metrics}
            save_json(receipt, record)
            return {"status": "OK", "mode": "COLD", "model": "H", "new_fit": True, **record}


class StudentReActAgent(DevelopmentAgent):
    def __init__(self, toolbox, model=None, max_steps=8):
        require(model is None or callable(model), "OFFLINE_PLANNER")
        super().__init__(toolbox, model, max_steps)

    def train_if_needed(self, model_name="H", epochs=None):
        """Teacher TODO-5. Delegate only to the lifecycle permitted by this toolbox."""
        return self.toolbox.train_model(model_name, epochs)

    def build_prompt(self, question, scratchpad):
        """Teacher TODO-1. Offer every tool to the model and keep the task key fixed."""
        rules = (
            '你是上海地铁出站预测助理。用户主键已核对，工具实参使用该主键。'
            '每次只输出一个JSON对象。你自主选择下一个动作，所有数值从工具回执复制。'
            '动作格式 {"action":"search_events","arguments":{"date":"2017-07-27"}}。'
            '工具：search_poi(station) 查九类POI；search_events(date) 查当天清单含所有场馆；'
            'get_weather(date,start_time) 查回顾观测；encode_context(station,date) 查实际向量及活动门；'
            'train_model(model_name) 查冻结模型状态；predict_outflow(station,date,start_time,model_name) '
            '取得六窗预测。终答前查完题干要求核对的资料。遇到可重试错误可再调。H用双向历史、日历、HA。SE另用站点向量，'
            '活动分支仅正门启用。天气均不入模，活动不能当作因果解释。'
            '终答用 {"final":{...}}：直接复制最新预测回执的 answer_fields 对象，'
            '再加依据字段 "note"，按回执 inputs 说明双向历史、日历和HA，按题干解释其余已查资料。若查了天气，说明是归档观测及是否入模。若查了活动，列出所有已查场馆，并区分正门、零门、无列项或资料不可用。'
            '任何数字回答都必须先有本次 predict_outflow 的成功回执。工具明确不可用才输出缺件说明。'
            '若观察到 FINAL_NEEDS_FORECAST_RECEIPT，表示尚未取得真实数字，应继续用工具。'
            '若观察到 FINAL_NUMERIC_OR_KEY，按成功回执里的 answer_fields 修正。不要给推理过程或未检索事实。'
        )
        if len(scratchpad) == self.max_steps - 1:
            rules += "现在只剩最后一步，只能输出 final。"
        return [dict(role="system", content=rules),
                dict(role="user", content=json.dumps(
                    {"question": question, "key": self.toolbox.key, "observations": scratchpad},
                    ensure_ascii=False, separators=(",", ":")))]

    def act(self, action, payload):
        """Teacher TODO-2. Validate exact argument names, bound station and time before dispatch."""
        require(action in SIGNATURES and type(payload) is dict, "ACTION")
        fields = SIGNATURES[action]
        allowed = {name.rstrip("?") for name in fields} - {"epochs"}
        required = {name for name in fields if not name.endswith("?")}
        require(required <= payload.keys() <= allowed, "FIELDS")
        if "station" in payload:
            require(self.toolbox.resolve(payload["station"]) == self.toolbox.i, "KEY")
        for name in set(payload) - {"station"}:
            require(payload[name] == self.toolbox.key[name], "KEY")
        tool = self.train_if_needed if action == "train_model" else getattr(self.toolbox, action)
        result = tool(**payload)
        require(result["request"] == self.toolbox.request, "EVIDENCE_SCOPE")
        if result["status"] == "OK":
            self.toolbox.observed[action] = result
        return result

    def observe(self, scratchpad, thought, action, payload, observation):
        """Teacher TODO-3. Feed actual bound arguments, evidence and status into the next turn."""
        # The receipt already binds full source hashes. Display the short ID in the model context.
        visible = {k: v for k, v in observation.items()
                   if k not in {"request", "key", "full_values", "artifact", "numeric_check"}}
        return [*scratchpad, {"action": action, "arguments": payload, "observation": visible}]

    def run(self, question, key=None):
        """Teacher TODO-4. Execute up to eight actual model generations, with one format repair."""
        require(type(question) is str, "QUERY")
        parsed_key = self.toolbox.parse_request(question)
        if key is not None:
            require(self.toolbox.resolve(key["station"]) == self.toolbox.resolve(parsed_key["station"])
                    and parse_day(key["date"]) == parse_day(parsed_key["date"])
                    and slot(key["start_time"]) == slot(parsed_key["start_time"]), "CASE_KEY")
        self.toolbox.bind(parsed_key)
        scratchpad = []
        self.events = []
        finished = None
        errors = 0
        status = "STEP_LIMIT"
        started = time.monotonic()
        if self.model is None:
            status = "NO_LOCAL_PLANNER"
        else:
            for index in range(self.max_steps):
                step_begin = time.monotonic()
                row = {"step": index + 1, "raw_json": None, "action": None, "arguments": None}
                try:
                    raw = self.model(self.build_prompt(question, scratchpad))
                except (TimeoutError, RuntimeError, ValueError) as exc:
                    row["observation"] = {"status": "PLANNER_ERROR", "error": type(exc).__name__}
                    status = "PLANNER_ERROR"
                    row["seconds"] = time.monotonic() - step_begin
                    self.events.append(row)
                    break
                # Do not record unexpected prose from the model. The loader constrains output to JSON.
                try:
                    require(type(raw) is str and len(raw) <= 8192, "FORMAT")
                    row["raw_output"] = raw if raw.lstrip().startswith("{") else None
                    parsed = strict(raw)
                    row["raw_json"] = parsed
                    if set(parsed) == {"final"}:
                        require(type(parsed["final"]) is dict, "FINAL_FIELDS")
                        row["action"] = "final"
                        candidate = parsed["final"]
                        require(isinstance(candidate.get("note"), str) and candidate["note"].strip(), "FINAL_FIELDS")
                        if self.toolbox.receipt is None:
                            blockers = {"UNAVAILABLE", "NOT_READY", "INVALID_ARTIFACT"}
                            require(set(candidate) == {"note"} and any(
                                item["observation"]["status"] in blockers for item in self.events),
                                "FINAL_NEEDS_FORECAST_RECEIPT")
                            status = "FINAL_UNAVAILABLE"
                        else:
                            expected = self.toolbox.receipt["answer_fields"]
                            offered = {k: v for k, v in candidate.items() if k != "note"}
                            require(offered == expected, "FINAL_NUMERIC_OR_KEY")
                            status = "FINAL"
                        finished = candidate
                        observation = {"status": status}
                    else:
                        require(index < self.max_steps - 1, "FINAL_REQUIRED")
                        require(set(parsed) == {"action", "arguments"}, "FORMAT")
                        require(type(parsed["action"]) is str, "ACTION")
                        row["action"], row["arguments"] = parsed["action"], parsed["arguments"]
                        observation = self.act(row["action"], row["arguments"])
                except (ValueError, KeyError, TypeError, OverflowError, OSError, RuntimeError) as exc:
                    errors += 1
                    code = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
                    observation = {"status": "ERROR", "error": code, "retryable": errors <= 1}
                row["observation"] = observation
                row["seconds"] = time.monotonic() - step_begin
                self.events.append(row)
                if finished is not None:
                    break
                if errors > 1:
                    status = "ERROR_LIMIT"
                    break
                scratchpad = self.observe(scratchpad, "", row["action"], row["arguments"], observation)
        return {"question": question, "request": self.toolbox.request, "key": self.toolbox.key,
                "steps": self.events, "status": status, "final": finished,
                "prediction": self.toolbox.receipt, "seconds": time.monotonic() - started}


ALIASES = {
    "人民广场": "People's Square",
    "静安寺": "Jing'an Temple",
    "迪士尼": "Disney Resort",
    "陆家嘴": "Lujiazui",
    "南京西路": "West Nanjing Road",
    "南京东路": "East Nanjing Road",
    "陕西南路": "South Shaanxi Road",
    "常熟路": "Changshu Road",
    "上海体育馆": "Shanghai Indoor Stadium",
    "上海体育场": "Shanghai Stadium",
    "虹口足球场": "Hongkou Football Stadium",
    "徐泾东": "East Xujing",
    "花木路": "Huamu Road",
    "中华艺术宫": "China Art Museum",
    "世博大道": "Expo Avenue",
    "源深体育中心": "Yuanshen Sports Center",
    "上海火车站": "Shanghai Railway Station",
}
CPU_ATOL = 0.02  # People, float32 CPU vs CUDA inference. Exact key and hashes are required separately.
ROUND_DIGITS = 1


def parse_day(value):
    require(type(value) is str, "DATE")
    chinese = re.fullmatch(r"(\d{4})年(\d{1,2})月(\d{1,2})日", value)
    if chinese:
        value = date(*(int(x) for x in chinese.groups())).isoformat()
    require(re.fullmatch(r"\d{4}-\d{2}-\d{2}", value), "DATE")
    return (date.fromisoformat(value) - FIRST).days


class ToolBox:
    """Six course tools. Assemble from verified private assets, never from an online service."""

    def __init__(self, *, model_name, registry, split, rows, days, gate, station_embeddings,
                 event_embeddings, encoder, weather, predictor, archives, allow_timeout=False,
                 shared_predictions=None):
        require(model_name in ("H", "SE") and split in ("val", "test"), "TOOLBOX_SCOPE")
        self.model_name = model_name
        self.registry = registry
        self.rows = rows
        self.index = {int(row["id"]): i for i, row in enumerate(rows)}
        require(len(self.index) == len(rows) == 302, "STATION_AXIS")
        self.days = days
        self.gate = gate
        self.station_embeddings = station_embeddings
        self.event_embeddings = event_embeddings
        self.encoder = encoder
        self.weather = weather
        self.predictor = predictor
        self.archives = archives
        self.lo, self.hi = (86, 98) if split == "val" else (98, 123)
        self.allow_timeout = allow_timeout
        self.cache = shared_predictions if shared_predictions is not None else {}
        self.key = None

    def resolve(self, candidate):
        if isinstance(candidate, Integral) and not isinstance(candidate, bool):
            candidate = str(candidate)
        require(type(candidate) is str, "STATION")
        name = normalized(candidate)
        match = re.fullmatch(r"(.*?)\s*\((\d+)\)", name)
        specified_id = int(match[2]) if match else None
        if match:
            name = match[1].strip()
        name = normalized(ALIASES.get(name, name))
        if name.isdigit():
            station_id = int(name)
            require(station_id in self.index, "STATION")
            return self.index[station_id]
        ids = [int(row["id"]) for row in self.rows if normalized(row["name"]) == name]
        if specified_id is not None:
            ids = [sid for sid in ids if sid == specified_id]
        require(len(ids) == 1, "STATION")
        return self.index[ids[0]]

    def parse_request(self, question):
        dates = re.findall(r"\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日|\d{4}-\d{2}-\d{2}", question)
        origins = re.findall(r"(?<!\d)(?:1[2-9]|20):(?:00|30)(?!\d)", question)
        ids = re.findall(r"站号\s*(\d+)", question)
        require(len(dates) == len(origins) == 1 and len(ids) <= 1, "UNIQUE_QUERY_KEY")
        text = normalized(question)
        aliases = [(alias, normalized(target)) for alias, target in ALIASES.items() if alias in text]
        names = {target for _, target in aliases}
        names.update(normalized(row["name"]) for row in self.rows
                     if normalized(row["name"]) in text)
        # Where an exact longer station name contains another, keep the explicitly typed longer name.
        names = {name for name in names if not any(name in other and name != other for other in names)}
        if ids:
            require(not names or (len(names) == 1 and
                    normalized(self.rows[self.resolve(ids[0])]["name"]) in names), "STATION_ID_MISMATCH")
            station = ids[0]
        else:
            require(len(names) == 1, "UNIQUE_STATION")
            station, = names
        return {"station": station, "date": re.sub(r"\s+", "", dates[0]), "start_time": origins[0]}

    def bind(self, key):
        require(set(key) == {"station", "date", "start_time"}, "QUERY")
        self.i, self.d, self.e = self.resolve(key["station"]), parse_day(key["date"]), slot(key["start_time"])
        require(self.lo <= self.d < self.hi, "OUT_OF_SCOPE")
        self.key = dict(station=int(self.rows[self.i]["id"]), date=(FIRST + timedelta(days=self.d)).isoformat(),
                        start_time=stamp(self.e), model_name=self.model_name)
        self.request = digest([self.key, time.monotonic_ns()])
        self.observed = {}
        self.receipt = None
        self.timeout_triggered = False

    def reply(self, **result):
        evidence = {"key": self.key, "request": self.request, **result}
        return {**evidence, "receipt_id": digest(evidence)[:16]}

    def search_poi(self, station):
        require(self.resolve(station) == self.i, "KEY")
        row = self.rows[self.i]
        return self.reply(status="OK", name=row["name"], counts=row["counts"],
                          used=self.model_name == "SE", source="Teacher POI within 500 m. Snapshot date in 2017 unverified.")

    def search_events(self, date):
        require(parse_day(date) == self.d, "KEY")
        day = self.days.get(self.d)
        if day is None:
            return self.reply(status="UNAVAILABLE", reason="activity archive not available for this day")
        return self.reply(status="OK", items=day["items"], source="teacher activity list",
                          scope="Same-day listed events. Advance publication unverified.")

    def get_weather(self, date, start_time):
        require(parse_day(date) == self.d and slot(start_time) == self.e, "KEY")
        if self.allow_timeout and not self.timeout_triggered:
            self.timeout_triggered = True
            return self.reply(status="RETRYABLE_TIMEOUT", retryable=True, injected=True,
                              source="documented local acceptance fault")
        try:
            observed = self.weather[self.d][self.e:self.e + 6]
        except KeyError:
            return self.reply(status="UNAVAILABLE", used=False, reason="no archived observations")
        require(observed.shape == (6, 4) and np.isfinite(observed).all(), "WEATHER")
        return self.reply(status="OK", used=False, forecast_available=False,
                          source="teacher archive/interpolation, retrospective observations only",
                          features=["temperature_2m", "apparent_temperature", "rain", "wind_speed_10m"],
                          ranges=np.round(np.stack([observed.min(0), observed.max(0)], axis=-1), 2).tolist())

    def activity_state(self):
        day = self.days.get(self.d)
        if day is None or self.event_embeddings is None or self.gate is None:
            return "unavailable", None, None
        vector = np.asarray(self.event_embeddings[self.d])
        gate = float(self.gate[self.d][self.i])
        require(vector.ndim == 1 and np.isfinite(vector).all() and 0 <= gate <= 1, "ACTIVITY")
        if not day["items"]:
            require(gate == 0 and not np.any(vector), "UNLISTED_NONZERO")
            return "unlisted", gate, vector
        require(np.linalg.norm(vector) > 0, "EMPTY_ACTIVITY_ENCODING")
        return ("positive_gate" if gate > 0 else "zero_gate"), gate, vector

    def encode_context(self, station, date):
        require(self.resolve(station) == self.i and parse_day(date) == self.d, "KEY")
        if self.model_name == "H":
            return self.reply(status="OK", used=False, reason="H has no text branches")
        if self.station_embeddings is None or self.encoder is None:
            return self.reply(status="UNAVAILABLE", reason="verified station embedding missing")
        state, gate, event_vector = self.activity_state()
        station_vector = self.station_embeddings[self.i]
        require(station_vector.ndim == 1 and np.isfinite(station_vector).all()
                and abs(float(np.linalg.norm(station_vector)) - 1) < 1e-4, "STATION_ENCODING")
        return self.reply(status="OK", station_used=True, station_dimension=len(station_vector),
                          activity_state=state, gate=gate, event_used=state == "positive_gate",
                          event_dimension=len(event_vector) if event_vector is not None else None,
                          encoder=self.encoder, station_text_sha256=self.rows[self.i]["sha256"],
                          artifact={"station": hashlib.sha256(station_vector.tobytes()).hexdigest(),
                                    "event": hashlib.sha256(event_vector.tobytes()).hexdigest()
                                    if event_vector is not None else None},
                          note="The positive gate shows input participation. Causal effects are untested.")

    def train_model(self, model_name, epochs=None):
        require(model_name == self.model_name and epochs is None, "CONTRACT")
        state = self.registry.train_model(model_name)
        return self.reply(**state)

    def predict_outflow(self, station, date, start_time, model_name=None):
        require(self.resolve(station) == self.i and parse_day(date) == self.d
                and slot(start_time) == self.e and model_name in (None, self.model_name), "KEY")
        ready = self.registry.train_model(self.model_name)
        if ready["status"] != "OK":
            return self.reply(status=ready["status"])
        artifact = ready["version"]
        cache_key = (self.model_name, artifact, self.d, self.e)
        cached = cache_key in self.cache
        started = time.monotonic()
        if not cached:
            actual = np.asarray(self.predictor(self.model_name, self.d, self.e), dtype="f8")
            reference = np.asarray(self.archives[self.model_name][self.d][self.e - 12], dtype="f8")
            require(actual.shape == reference.shape == (6, 302) and np.isfinite(actual).all()
                    and np.isfinite(reference).all(), "FORECAST_ARRAY")
            actual = np.maximum(actual, 0)
            differences = np.abs(actual - np.maximum(reference, 0))
            check = {"n": differences.size, "max_abs": float(differences.max()),
                     "outside_atol": int((differences > CPU_ATOL).sum()), "atol": CPU_ATOL}
            require(check["outside_atol"] == 0, "REINFERENCE_MISMATCH")
            self.cache[cache_key] = (actual, check)
        array, check = self.cache[cache_key]
        values = array[:, self.i]
        state, gate = "excluded", None
        if self.model_name == "SE":
            state, gate, _ = self.activity_state()
            if state == "unavailable":
                return self.reply(status="UNAVAILABLE", reason="verified activity input is missing")
        basis = ["history", "calendar", "HA"]
        if self.model_name == "SE":
            basis += ["POI"] + (["activity"] if state == "positive_gate" else [])
        fields = {"model": self.model_name, "direction": "出站", "unit": "人次", "source": "A0c",
                  "station": self.key["station"], "date": self.key["date"],
                  "rows": [[stamp(self.e + i) + "-" + stamp(self.e + i + 1),
                            round(float(value), ROUND_DIGITS)] for i, value in enumerate(values)]}
        self.receipt = self.reply(status="OK", answer_fields=fields, full_values=values.tolist(),
                                  artifact=artifact, numeric_check=check, model_cache_hit=cached,
                                  history_windows=12, weather_used=False, inputs=basis,
                                  forecast_seconds=time.monotonic() - started,
                                  activity_state=state, gate=gate)
        return self.receipt


QWEN_REPOSITORY = "Qwen/Qwen2.5-1.5B-Instruct-GGUF"
QWEN_REVISION = "91cad51170dc346986eccefdc2dd33a9da36ead9"
QWEN_SHA256 = "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"
QWEN_FILE = "qwen2.5-1.5b-instruct-q4_k_m.gguf"


class LocalPlanner:
    """Pinned local Qwen instruction model. JSON grammar restricts format only."""

    def __init__(self, path, threads=4):
        from llama_cpp import Llama, LlamaGrammar, __version__

        require(hash_file(path) == QWEN_SHA256, "LOCAL_MODEL_IDENTITY")
        require(1 <= threads <= 4, "CPU_THREADS")
        self.model = Llama(model_path=str(path), n_ctx=4096, n_batch=256, n_threads=threads,
                           n_threads_batch=threads, n_gpu_layers=0, seed=42,
                           chat_format="chatml", verbose=False)
        self.config = {"repo": QWEN_REPOSITORY, "revision": QWEN_REVISION, "sha256": QWEN_SHA256,
                       "file": QWEN_FILE, "license": "Apache-2.0", "runtime": "llama-cpp-python",
                       "runtime_version": __version__, "chat_format": "chatml", "device": "cpu",
                       "n_ctx": 4096, "n_batch": 256, "threads": threads, "seed": 42, "top_k": 1,
                       "temperature": 0, "max_new_tokens": 420, "repeat_penalty": 1,
                       "grammar": "JSON schema action/final; no action ordering or value constraints"}
        # No domain values appear in this grammar. Actions and answer values are chosen by Qwen.
        props = {"station": {"type": "integer"}, "date": {"type": "string"},
                 "start_time": {"type": "string"}, "model_name": {"type": "string"}}
        variants = []
        for name, signature in SIGNATURES.items():
            keys = [k.rstrip("?") for k in signature if k.rstrip("?") != "epochs"]
            variants.append({"type": "object", "additionalProperties": False,
                             "properties": {"action": {"const": name},
                                            "arguments": {"type": "object", "additionalProperties": False,
                                                          "properties": {k: props[k] for k in keys},
                                                          "required": keys}},
                             "required": ["action", "arguments"]})
        final = {"model": {"type": "string"}, "direction": {"type": "string"},
                 "unit": {"type": "string"}, "source": {"type": "string"},
                 "station": {"type": "integer"}, "date": {"type": "string"},
                 "rows": {"type": "array", "items": {"type": "array",
                                                           "items": {"anyOf": [{"type": "string"}, {"type": "number"}]},
                                                           "minItems": 2, "maxItems": 2},
                          "minItems": 6, "maxItems": 6},
                 "note": {"type": "string"}}
        variants.append({"type": "object", "additionalProperties": False,
                         "properties": {"final": {"anyOf": [
                             {"type": "object", "properties": final, "required": list(final),
                              "additionalProperties": False},
                             {"type": "object", "properties": {"note": {"type": "string"}},
                              "required": ["note"], "additionalProperties": False}]}},
                         "required": ["final"]})
        self.grammar = LlamaGrammar.from_json_schema(json.dumps({"anyOf": variants}), verbose=False)

    def __call__(self, messages):
        result = self.model.create_chat_completion(
            messages=messages, max_tokens=self.config["max_new_tokens"],
            temperature=self.config["temperature"], top_k=self.config["top_k"],
            repeat_penalty=self.config["repeat_penalty"], seed=self.config["seed"], grammar=self.grammar)
        answer = result["choices"][0]["message"]["content"]
        require(type(answer) is str, "LOCAL_OUTPUT")
        return answer
