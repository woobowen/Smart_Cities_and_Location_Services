"""Run the student's offline planner against separately checked course forecasts."""

from __future__ import annotations

import argparse
from collections import Counter
import csv
import fcntl
import json
import os
from pathlib import Path
from unicodedata import normalize

import numpy as np

from task3.cpu.facts import category, read_poi
from task3.formal.a_data import SPLITS, validate_station
from task3.formal.react_agent_student import (
    CPU_ATOL, ROUND_DIGITS, LocalPlanner, ModelRegistry, StudentReActAgent, ToolBox,
    digest, hash_file, parse_day, require, save_json, slot, stamp, utc,
)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def table(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def load_npz(path):
    with np.load(path, allow_pickle=False) as source:
        return {key: source[key] for key in source.files}


TEACHER_DATA = {
    "poi_features.csv": "7db040a42f46ab92041cb97fac52cf45fd4cf8ab159e760ba3d2f0d185d6c012",
    "event_list.json": "6050d5c69b0fb57ee03ad744248d7ad0c40dfeebb5ef1839dd895c8af8d639a1",
    "stationInfo.csv": "a180d4582b696ed5fb70d5d5544bab7a6b6ceecc22bdefb100108c9a15b64fe4",
}


def geometry_gate(stations, venue):
    angle = np.deg2rad(np.asarray([*stations, venue], dtype="f8"))
    lon, lat = angle.T
    xyz = np.column_stack((np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)))
    central = np.arctan2(np.linalg.norm(np.cross(xyz[:-1], xyz[-1]), axis=1), xyz[:-1] @ xyz[-1])
    gate = np.exp(-6371000 * central / 800).astype("f")
    return np.where(gate < .05, 0, gate)


def archives(teacher, data, text, phase, use_se, freeze=None):
    """Verify actual tool facts and embedding axes with an independent venue/day expansion."""
    root = teacher / "data"
    require(all(hash_file(root / name) == file_hash for name, file_hash in TEACHER_DATA.items()),
            "TEACHER_IDENTITY")
    lo, hi = SPLITS[phase]
    # Forecast model input view is separate. This tool step reads only the oracle weather metadata.
    oracle_path = data / f"{phase}-oracle.npz"
    source_view = read_json(data / f'a-{"test" if phase == "test" else "dev"}-data.json')
    model_view = data / f"{phase}.npz"
    require(source_view["files"][oracle_path.name] == hash_file(oracle_path)
            and source_view["files"][model_view.name] == hash_file(model_view), "SPLIT_VIEW_IDENTITY")
    if phase == "test":
        require(freeze is not None and source_view["freeze"] == hash_file(freeze), "ORACLE_FREEZE")
    oracle = load_npz(oracle_path)
    ids = oracle["ids"]
    validate_station(ids)
    require(np.array_equal(oracle["days"], np.arange(lo, hi)), "ORACLE_DAYS")
    weather = {int(d): oracle["weather"][i] for i, d in enumerate(oracle["days"])}
    texts = read_json(root / "station_texts.json")
    poi = {int(row["stationID"]): row for row in table(root / "poi_features.csv")}
    rows = [read_poi(poi[int(i)], int(i), texts[str(i)]) for i in ids]
    if use_se:
        lookup = read_json(text / "station-facts" / "lookup.json")
        require(lookup == rows, "ENCODED_STATION_CORPUS")
    info = {int(row["stationID"]): row for row in table(root / "stationInfo.csv")}
    coordinates = [[float(info[int(i)]["lon"]), float(info[int(i)]["lat"])] for i in ids]
    event = read_json(root / "event_list.json")
    days, computed_gate = {}, np.zeros((hi - lo, len(ids)), dtype="f")
    for item_day in range(lo, hi):
        # Deduplicate across source records, then preserve every venue.
        records = set()
        for i, (start, end, venue, title, _) in enumerate(event["events"], 1):
            if parse_day(start) <= item_day <= parse_day(end):
                records.add((venue, category(i), normalize("NFC", title.strip())))
                g = geometry_gate(coordinates, event["venues"][venue])
                computed_gate[item_day - lo] = np.maximum(computed_gate[item_day - lo], g)
        days[item_day] = {"items": [dict(venue=v, category=c, title=t) for v, c, t in sorted(records)]}
    station_vector, event_vector, gate, encoder = None, None, None, None
    if use_se:
        station = load_npz(text / "station.npz")
        encoded_info = read_json(text / f'text-{"test" if phase == "test" else "dev"}.json')
        if phase == "test":
            require(encoded_info["freeze_sha256"] == hash_file(freeze), "ENCODER_FREEZE")
        receipt = encoded_info["activities"][phase]
        event_path, corpus_path = text / f"event-{phase}.npz", text / f"event-{phase}.json"
        require(receipt["array_sha256"] == hash_file(event_path)
                and receipt["corpus_sha256"] == hash_file(corpus_path), "ENCODER_ARTIFACT")
        events = load_npz(event_path)
        require(np.array_equal(station["ids"], ids) and np.array_equal(events["ids"], ids)
                and np.array_equal(events["days"], np.arange(lo, hi)), "VECTOR_KEYS")
        station_vector = station["S"]
        require(station_vector.shape == (302, 512) and events["embedding"].shape == (hi - lo, 512)
                and events["gate"].shape == computed_gate.shape, "VECTOR_DIMENSIONS")
        require(np.array_equal(computed_gate > 0, events["gate"] > 0)
                and np.allclose(computed_gate, events["gate"], rtol=0, atol=1e-6), "GATE_MISMATCH")
        list_payload = read_json(corpus_path)
        if isinstance(list_payload, dict):
            list_payload = list_payload["records"]
        require(len(list_payload) == len(days) and all(
            record["items"] == days[j]["items"] for j, record in zip(days, list_payload, strict=True)
        ), "ENCODED_ACTIVITY_CORPUS")
        event_vector = {j: events["embedding"][j - lo] for j in days}
        gate = {j: events["gate"][j - lo] for j in days}
        encoder = {"model": encoded_info["model"], "revision": encoded_info["revision"],
                   "station_artifact": hash_file(text / "station.npz")[:16],
                   "event_artifact": hash_file(text / f"event-{phase}.npz")[:16],
                   "projection_width": 512}
    return {"rows": rows, "days": days, "weather": weather, "station_embeddings": station_vector,
            "event_embeddings": event_vector, "gate": gate, "encoder": encoder}


def prediction_archives(args, phase, active):
    lo, hi = SPLITS[phase]
    evidence = {arm: {} for arm in active}
    if phase == "test":
        require(args.confirmed is not None and args.freeze is not None, "CONFIRM_FIRST")
        freeze, start = read_json(args.freeze), read_json(args.confirmed / "start.json")
        audit = read_json(args.confirmed / "independent.json")
        require(start["freeze_sha256"] == hash_file(args.freeze) and audit["station_key_scope"]["keys"] == 770100
                and set(audit["files"]) == set(freeze["arms"]), "CONFIRMATION_IDENTITY")
        # Published retention of the test summary and scores is part of confirmation completion.
        read_json(args.confirmed / "decision.json")
        for arm in active:
            evidence[arm] = {"files": {k: freeze["assets"][arm][k] for k in ("best.pt", "val.npz")},
                             "run": freeze["assets"][arm]["run.json"], "forecast": audit["files"][arm]}
    else:
        for arm in active:
            run = read_json(args.runs / arm / "run.json")
            evidence[arm] = {"files": {"best.pt": run["checkpoint_sha256"], "val.npz": run["validation_sha256"]},
                             "run": hash_file(args.runs / arm / "run.json"), "forecast": run["validation_sha256"]}
    outputs = {}
    for arm in active:
        path = args.runs / arm / f"{phase}.npz"
        record = evidence[arm]
        require(hash_file(path) == record["forecast"] and
                hash_file(args.runs / arm / "run.json") == record["run"], "FROZEN_ARCHIVE_IDENTITY")
        result = load_npz(path)
        validate_station(result["stations"])
        require(np.array_equal(result["day"], np.arange(lo, hi))
                and result["prediction"].shape == (hi - lo, 17, 6, 302)
                and np.isfinite(result["prediction"]).all(), "FORECAST_KEYS")
        outputs[arm] = {int(d): result["prediction"][i] for i, d in enumerate(result["day"])}
    return outputs, evidence


def audit_session(record, case, independently_known_venues):
    """Audit raw planner outputs using the saved call receipts, with no formatter substitution."""
    bound = record["key"]
    requested_slot = slot(case["start"])
    expected_windows = [
        f"{stamp(requested_slot + i)}-{stamp(requested_slot + i + 1)}" for i in range(6)]
    answer, receipt = record["final"] or {}, record["prediction"]
    actions = [step["action"] for step in record["steps"]]
    tools = {step["action"]: step["observation"] for step in record["steps"]
             if step["observation"]["status"] == "OK"}
    expected = None
    predicted = answer.get("rows", [])
    if receipt:
        expected = [round(x, ROUND_DIGITS) for x in receipt["full_values"]]
    valid = isinstance(predicted, list) and len(predicted) == 6 and all(
        isinstance(row, list) and len(row) == 2 and type(row[0]) is str and type(row[1]) in (int, float)
        for row in predicted)
    matches = [v == expected[i] for i, (_, v) in enumerate(predicted)] if expected and valid else []
    note = answer.get("note", "")
    if not isinstance(note, str):
        note = ""
    consistent = (
        answer.get("station") == bound["station"] and answer.get("date") == case["date"]
        and answer.get("model") == case["model"] and answer.get("source") == "A0c"
        and answer.get("unit") == "人次" and answer.get("direction") == "出站")
    request_scope = all(s["observation"].get("request", record["request"]) == record["request"]
                        and s["observation"].get("key", bound) == bound for s in record["steps"])
    weather_steps = [step["observation"] for step in record["steps"] if step["action"] == "get_weather"]
    fault = any(step.get("injected") and step["status"] == "RETRYABLE_TIMEOUT" for step in weather_steps)
    recovered = fault and any(step["status"] == "OK" for step in weather_steps)
    event_tool = tools.get("search_events", {})
    actual_venues = {row["venue"] for row in event_tool.get("items", [])}
    encoded = tools.get("encode_context", {})
    train = tools.get("train_model", {})
    complete = bool(receipt and consistent and valid and [p[0] for p in predicted] == expected_windows
                    and len(matches) == 6 and all(matches) and request_scope)
    required = {}
    if case["id"] == "5":
        required["all_six_selected"] = set(actions) >= {"search_poi", "search_events", "get_weather",
                                                       "encode_context", "train_model", "predict_outflow"}
        required["frozen_hot"] = train.get("mode") == "FROZEN_HOT" and train.get("new_fit") is False
    if case["id"] in ("4", "5", "8"):
        required["weather_retrieved_and_unused"] = (tools.get("get_weather", {}).get("used") is False
                                                     and receipt is not None and receipt["weather_used"] is False)
    if case["id"] in ("6", "7", "8"):
        state = {"6": "positive_gate", "7": "zero_gate", "8": "positive_gate"}[case["id"]]
        required["activity_input_verified"] = (receipt is not None and receipt["activity_state"] == state
                                               and encoded.get("activity_state") == state)
    if case["id"] == "8":
        required["all_venues_returned"] = actual_venues == independently_known_venues and len(actual_venues) >= 2
        required["all_venues_named"] = all(venue in note for venue in actual_venues) and len(actual_venues) >= 2
    if case["id"] in ("5", "8") and case["round"] == 2:
        required["fault_recovered"] = recovered
    return {"numeric_complete": complete, "numeric_matches": sum(matches), "numeric_expected": 6,
            "raw_final_returned": record["final"] is not None, "case_requirements": required,
            "rejected_final_attempts": sum(step["action"] == "final"
                                           and step["observation"]["status"] == "ERROR"
                                           for step in record["steps"]),
            "program_checks_pass": complete and all(required.values()),
            "request_scope": request_scope, "observed_tools": sorted(tools), "actions": actions,
            "successful_json": sum(step["raw_json"] is not None for step in record["steps"]),
            "generations": len(record["steps"]), "fault_seen": fault, "fault_recovered": recovered,
            "actual_activity_state": receipt["activity_state"] if receipt else None,
            "numeric_cpu_check": receipt["numeric_check"] if receipt else None,
            "forecast_cache_hit": receipt["model_cache_hit"] if receipt else False,
            "cache_direct_seconds": receipt["forecast_seconds"] if receipt else None,
            "venues_in_receipt": len(actual_venues), "seconds": record["seconds"]}


def run(args):
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    os.environ["HF_HUB_OFFLINE"] = "1"
    import torch

    from task3.formal.a_train import Forecast

    require(1 <= args.threads <= 4, "CPU_THREADS")
    torch.set_num_threads(args.threads)
    phase = "test" if args.phase == "test" else "val"
    if phase == "test":
        require(args.cases is not None, "TEST_CASES")
        deck = table(args.cases)
        require(len(deck) == 8 and [row["id"] for row in deck] == list(map(str, range(1, 9))), "CASE_ROSTER")
        deck = [row | {"round": repeat} for repeat in (1, 2) for row in deck]
    else:
        deck = [{"id": "dev-H", "model": "H", "station": "静安寺", "date": "2017-07-28", "start": "16:00",
                 "round": 1, "question": "请用 H 核对 2017 年 7 月 28 日静安寺从 16:00 起的六窗出站预测，说明输入。"}]
        if (args.runs / "SE" / "run.json").is_file():
            deck = [{"id": "dev-SE", "model": "SE", "station": "南京西路", "date": "2017-07-28",
                         "start": "16:00", "round": 1, "question":
                             "请用 SE 检查 2017 年 7 月 28 日南京西路从 16:00 起的六窗出站预测。"
                             "核模型、周边、天气、同日活动及活动编码，给出六窗数值。"}]
    active = sorted({case["model"] for case in deck})
    if phase == "test":
        require(args.freeze is not None, "CONFIRM_FIRST")
        frozen_models = read_json(args.freeze)["assets"]
        active = [arm for arm in active if arm in frozen_models]
    predicted, frozen = prediction_archives(args, phase, active)
    assets = archives(args.teacher, args.data, args.text, phase, "SE" in active, args.freeze)
    models = {}

    def forecast(arm, day, origin):
        if arm not in models:
            models[arm] = Forecast(arm, args.data, args.text, args.teacher / "models.py",
                                   args.runs / arm, phase=phase, device="cpu")
        return models[arm](day, origin)

    registry = ModelRegistry(args.runs, frozen=frozen)
    planner = LocalPlanner(args.gguf, args.threads)
    config = {"phase": phase, "planner": planner.config, "model_artifacts": frozen,
              "cases": digest(deck), "steps": 8, "max_sessions": len(deck), "numeric_cpu_atol": CPU_ATOL,
              "round_digits": ROUND_DIGITS, "student_sha256": hash_file(Path(__file__).with_name("react_agent_student.py")),
              "runner_sha256": hash_file(__file__), "torch": str(torch.__version__), "numpy": np.__version__}
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (args.output / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        existing = args.output / "config.json"
        if existing.exists():
            require(read_json(existing) == config, "AGENT_IDENTITY_CHANGED")
        else:
            save_json(existing, config)
        shared_predictions = {}
        aggregate = []
        for case in deck:
            tag = f'{case["id"]}-{case["round"]}'
            path = args.output / f"case-{tag}.json"
            if path.exists():
                previous = read_json(path)
                require(previous["run_id"] == digest(config), "SESSION_IDENTITY_CHANGED")
                aggregate.append(previous["audit"])
                continue
            pending = args.output / f"started-{tag}.json"
            if pending.exists():
                # A started conversation cannot be quietly replayed under a fresh context.
                audit = {"id": case["id"], "round": case["round"], "status": "INTERRUPTED",
                         "program_checks_pass": False, "numeric_complete": False, "raw_final_returned": False,
                         "numeric_matches": 0, "numeric_expected": 6, "successful_json": 0,
                         "generations": None, "fault_seen": False, "fault_recovered": False}
                save_json(path, {"run_id": digest(config), "audit": audit})
                aggregate.append(audit)
                continue
            if case["model"] not in active:
                audit = {"id": case["id"], "round": case["round"], "model": case["model"],
                         "status": "BLOCKED_MODEL", "program_checks_pass": False, "numeric_complete": False,
                         "raw_final_returned": False, "numeric_matches": 0, "numeric_expected": 6,
                         "successful_json": 0, "generations": 0, "fault_seen": False, "fault_recovered": False}
                save_json(path, {"run_id": digest(config), "audit": audit})
                aggregate.append(audit)
                continue
            save_json(pending, {"run_id": digest(config), "utc": utc()})
            toolbox = ToolBox(model_name=case["model"], registry=registry, split=phase,
                              predictor=forecast, archives=predicted, shared_predictions=shared_predictions,
                              allow_timeout=case.get("second_session_only") == "get_weather首次模拟超时"
                              and case["round"] == 2, **assets)
            agent = StudentReActAgent(toolbox, planner)
            key = {"station": case["station"], "date": case["date"], "start_time": case["start"]}
            record = agent.run(case["question"], key)
            listed = {item["venue"] for item in assets["days"][toolbox.d]["items"]}
            audit = {"id": case["id"], "round": case["round"], "model": case["model"],
                     "status": record["status"], **audit_session(record, case, listed)}
            save_json(path, {"run_id": digest(config), "audit": audit, "raw": record,
                             "tool_answer": record["prediction"]["answer_fields"] if record["prediction"] else None})
            print(json.dumps(audit, ensure_ascii=False), flush=True)
            aggregate.append(audit)
        summary = {"phase": phase, "planner": planner.config, "cases": aggregate,
                   "status": dict(Counter(row["status"] for row in aggregate)),
                   "program_checks_pass": sum(row["program_checks_pass"] for row in aggregate),
                   "numeric_complete": sum(row["numeric_complete"] for row in aggregate),
                   "numeric_matches": sum(row["numeric_matches"] for row in aggregate),
                   "numeric_expected": sum(row["numeric_expected"] for row in aggregate),
                   "sessions": len(aggregate), "fault_seen": sum(row["fault_seen"] for row in aggregate),
                   "fault_recovered": sum(row["fault_recovered"] for row in aggregate),
                   "generations": sum(row["generations"] or 0 for row in aggregate),
                   "successful_json": sum(row["successful_json"] for row in aggregate),
                   "sessions_with_unknown_generations": sum(row["generations"] is None for row in aggregate)}
        if not (args.output / "summary.json").exists():
            save_json(args.output / "summary.json", summary)
        print(json.dumps(summary, ensure_ascii=False))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("phase", choices=("dev", "test"))
    for attr in ("data", "runs", "text", "teacher", "gguf", "output"):
        cli.add_argument("--" + attr, required=True, type=Path)
    for attr in ("freeze", "confirmed", "cases"):
        cli.add_argument("--" + attr, type=Path)
    cli.add_argument("--threads", default=4, type=int)
    run(cli.parse_args())


if __name__ == "__main__":
    main()
