"""Offline reviewer for the actual requests, replies, tool receipts and credits."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path

PEAK = {"ecnu-max": (600, 2400), "ecnu-plus": (160, 640)}
LIMIT = 10_000 * 1_000_000
TOOLS = {"search_poi", "search_events", "get_weather", "encode_context", "train_model", "predict_outflow"}
REQUIRED = {
    "Q1": {"predict_outflow"}, "Q2": {"predict_outflow"}, "Q3": {"predict_outflow"},
    "Q4": {"get_weather", "predict_outflow"}, "Q5": TOOLS,
    "Q6": {"search_poi", "search_events", "encode_context", "predict_outflow"},
    "Q7": {"search_poi", "search_events", "encode_context", "predict_outflow"},
    "Q8": {"search_poi", "search_events", "encode_context", "get_weather", "predict_outflow"},
}
KEY_FIELDS = {
    "search_poi": {"station"}, "search_events": {"date"}, "get_weather": {"date", "start_time"},
    "encode_context": {"station", "date"}, "train_model": {"model_name"},
    "predict_outflow": {"station", "date", "start_time"},
}
FORBIDDEN_FIELDS = {
    "full_values", "artifact", "station_text_sha256", "numeric_check", "target", "truth",
    "station_embeddings", "event_embeddings", "key_path", "api_key",
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(data):
    explicit = json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False)
    return hashlib.sha256(explicit.encode()).hexdigest()


def within(values, reference, atol):
    return len(values) == len(reference) and all(
        abs(float(value) - float(expected)) <= atol
        for value, expected in zip(values, reference, strict=True)
    )


def row_matches(rows, expected):
    if not isinstance(rows, list) or len(rows) != len(expected):
        return 0
    return sum(isinstance(row, list) and len(row) == 2
               and row[0] == interval and type(row[1]) in (int, float, Decimal)
               and Decimal(str(row[1])) == Decimal(str(value))
               for row, (interval, value) in zip(rows, expected, strict=True))


def intervals(origin):
    start = datetime.fromisoformat("2000-01-01T" + origin)
    return [f"{start + timedelta(minutes=i*30):%H:%M}-{start + timedelta(minutes=(i+1)*30):%H:%M}"
            for i in range(6)]


def check_source(action, observed, ref, findings):
    if action == "predict_outflow":
        answer = observed.get("answer_fields", {})
        matched = row_matches(answer.get("rows"), ref["answer_rows"])
        if matched != 6:
            findings.append(f"six predictions differ from frozen reference ({matched}/6 exact)")
        checks = {
            "activity source": observed.get("activity_state") == ref["activity_state"],
            "no weather input": observed.get("weather_used") is False,
            "twelve input windows": observed.get("history_windows") == 12,
        }
        desired_inputs = {"history", "calendar", "HA"}
        if ref["key"]["model_name"] == "SE":
            desired_inputs.add("POI")
            if ref["activity_state"] == "positive_gate":
                desired_inputs.add("activity")
        normalize_basis = {
            "双向历史": "history", "日历": "calendar", "历史均值 HA": "HA",
            "512维站点向量": "POI", "活动向量（正门启用）": "activity",
        }
        basis = {normalize_basis.get(value, value) for value in observed.get("inputs", [])}
        checks["model inputs"] = basis == desired_inputs
        checks["prediction source"] = observed.get("prediction_source") == "既有冻结预测查询"
        if "history_interval" in observed:
            origin = datetime.fromisoformat("2000-01-01T" + ref["key"]["start_time"])
            history_start = origin - timedelta(hours=6)
            checks["forecast history interval"] = observed["history_interval"] == f"{history_start:%H:%M}-{origin:%H:%M}"
            checks["history sufficiency"] = observed.get("history_sufficient_for_model") is True
        if "history_window_minutes" in observed:
            checks["nominal 30-minute history windows"] = observed["history_window_minutes"] == 30
        findings.extend(label for label, ok in checks.items() if not ok)
    elif action == "get_weather":
        ranges = observed.get("ranges", [])
        if (len(ranges) != 4 or not all(within(row, expected, 0.00001) for row, expected in
                                      zip(ranges, ref["weather"], strict=True))
                or observed.get("used") is not False or observed.get("forecast_available") is not False):
            findings.append("weather ranges/retrospective nature")
    elif action == "encode_context" and ref["key"]["model_name"] == "SE":
        if (observed.get("station_used") is not True or observed.get("station_dimension") != 512
                or observed.get("event_used") != (ref["activity_state"] == "positive_gate")
                or observed.get("activity_state") != ref["activity_state"]
                or not within([observed.get("gate", -1)], [ref["gate"]], 1e-6)):
            findings.append("station dimension or event gate")
        if "encoding_artifact" in ref and observed.get("artifact") != ref["encoding_artifact"]:
            findings.append("station/event vector receipt hashes differ")
    elif action == "search_poi":
        if observed.get("name") != ref["station_name"] or observed.get("counts") != ref["poi_counts"]:
            findings.append("POI source name or counts")
    elif action == "search_events":
        seen = sorted([[item["venue"], item["title"]] for item in observed.get("items", [])])
        if seen != ref["events"]:
            findings.append("event catalogue title or venue")
    elif action == "train_model":
        if observed.get("mode") != "FROZEN_HOT" or observed.get("new_fit") is not False:
            findings.append("model state or fitting")


def turn_messages(generation):
    messages = generation.get("messages", [])
    if len(messages) != 2 or [entry.get("role") for entry in messages] != ["system", "user"]:
        return None
    try:
        return json.loads(messages[1]["content"])
    except (ValueError, KeyError, TypeError):
        return None


def verify_requests(record, generation, idx, ledger, trace_errors, generation_ids):
    label = record["label"]
    response = generation.get("response", {})
    actual_requests = generation.get("requests", [response])
    if not actual_requests or actual_requests[-1] != response:
        trace_errors.append(f"step {idx}: accepted API response differs from last request")
    for turn_request in actual_requests:
        api_id = turn_request.get("id", turn_request.get("ledger_id"))
        if api_id is not None:
            candidate = ledger.get(str(api_id))
            generation_ids.append(str(api_id))
            if candidate is None:
                trace_errors.append(f"step {idx}: absent API ledger row")
                continue
            compared = ("status", "usage", "returned_model", "payload_sha256")
            if any(turn_request.get(field) != candidate.get(field) for field in compared):
                trace_errors.append(f"step {idx}: API response metadata differs from ledger")
            content = turn_request.get("content")
            expected_digest = hashlib.sha256(content.encode("utf-8")).hexdigest() if isinstance(content, str) else None
            if candidate.get("response_sha256") != expected_digest:
                trace_errors.append(f"step {idx}: raw cloud reply digest differs")
            config = record.get("config", {})
            safe_messages = [{"role": item["role"], "content": item["content"]}
                             for item in generation.get("messages", [])]
            payload = {"model": record.get("requested_model"), "messages": safe_messages}
            for field in ("temperature", "stream", "thinking", "response_format", "max_tokens"):
                if field in config:
                    payload[field] = config[field]
            wire = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
            if (hashlib.sha256(wire).hexdigest() != candidate.get("payload_sha256")
                    or len(wire) != candidate.get("input_bytes")):
                trace_errors.append(f"step {idx}: request digest or byte count differs")
            if candidate.get("request_model") != record.get("requested_model"):
                trace_errors.append(f"step {idx}: API model differs from attempt request")
            if not str(candidate.get("label", "")).startswith(label + f"/{idx}"):
                trace_errors.append(f"step {idx}: API request label belongs to another attempt or step")
        elif turn_request.get("status") == "OK":
            trace_errors.append(f"step {idx}: successful cloud call has no ledger id")
    return response


def verify_attempt(record, refs, ledger):
    label = record["label"]
    case = str(record["case_id"])
    if case.isdigit():
        case = "Q" + case
    ref = refs.get(case)
    steps = record.get("steps", [])
    generations = record.get("generations", [])
    trace_errors, source_errors = [], []
    completed = defaultdict(list)
    observed_by_step = {}
    weather_faults = []
    generation_ids = []
    previous = []
    key = record.get("key")
    if ref and (record["question"] != ref["question"] or key != ref["key"]):
        source_errors.append("original question or primary key")
    if len(steps) != len(generations):
        trace_errors.append("step/generation count differs")

    for idx, (step, generation) in enumerate(zip(steps, generations), 1):
        action = step.get("action")
        args = step.get("arguments")
        obs = step.get("observation", {})
        status = obs.get("status")
        observed_by_step[idx] = obs
        request = turn_messages(generation)
        if step.get("step") != idx or generation.get("step", idx) != idx:
            trace_errors.append(f"step {idx}: nonsequential index")
        if request is None:
            trace_errors.append(f"step {idx}: missing request messages")
        else:
            if request.get("question") != record["question"] or request.get("key") != key:
                trace_errors.append(f"step {idx}: altered question/key")
            history = request.get("observations")
            if not isinstance(history, list) or len(history) != len(previous):
                trace_errors.append(f"step {idx}: incorrect number of prior observations")
            else:
                for prev, visible in zip(previous, history, strict=True):
                    returned = prev["observation"]
                    exposed = visible.get("observation", {})
                    safe_action = prev.get("action") if prev.get("action") in TOOLS | {"final"} else None
                    safe_args = None if returned.get("status") == "ERROR" else prev.get("arguments")
                    if ((visible.get("action"), visible.get("arguments")) != (safe_action, safe_args) or
                            exposed.get("status") != returned.get("status")):
                        trace_errors.append(f"step {idx}: altered prior action, arguments or status")
                    for field in FORBIDDEN_FIELDS & exposed.keys():
                        trace_errors.append(f"step {idx}: disallowed visible field {field}")
                    for field, value in exposed.items():
                        if field == "error" and value == "ACTION_OR_TOOL_ERROR":
                            continue
                        if field in returned and returned[field] != value:
                            trace_errors.append(f"step {idx}: projected value differs ({field})")
                    if returned.get("answer_fields") is not None and exposed.get("answer_fields") != returned["answer_fields"]:
                        trace_errors.append(f"step {idx}: omitted or changed prediction receipt rows")
        response = verify_requests(record, generation, idx, ledger, trace_errors, generation_ids)
        raw = step.get("raw_output")
        if raw is not None and raw != response.get("content"):
            trace_errors.append(f"step {idx}: stored action text differs from API response")
        if step.get("raw_json") is not None:
            try:
                parsed = json.loads(raw)
            except (ValueError, TypeError):
                parsed = None
            if parsed != step["raw_json"]:
                trace_errors.append(f"step {idx}: parsed model output differs")
            elif action and action != "final" and (parsed.get("action") != action or parsed.get("arguments") != args):
                trace_errors.append(f"step {idx}: tool dispatch differs from model JSON")
        if "receipt_id" in obs:
            receipt_host = {k: v for k, v in obs.items() if k != "receipt_id"}
            if (obs["receipt_id"] != digest(receipt_host)[:16] or obs.get("key") != key
                    or obs.get("request") != record.get("request")):
                trace_errors.append(f"step {idx}: receipt integrity, session or key differs")
        if action in TOOLS and status == "OK":
            required_fields = KEY_FIELDS[action]
            allowed_fields = required_fields | ({"model_name"} if action == "predict_outflow" else set())
            if (not isinstance(args, dict) or not required_fields <= args.keys() <= allowed_fields
                    or any(value != key[field] for field, value in args.items())):
                trace_errors.append(f"step {idx}: successful tool arguments differ from original query key")
            if "receipt_id" not in obs:
                trace_errors.append(f"step {idx}: successful tool has no receipt digest ID")
            completed[action].append(idx)
            if ref:
                check_source(action, obs, ref, source_errors)
        if action == "get_weather" and status == "RETRYABLE_TIMEOUT" and obs.get("injected") is True:
            if (obs.get("retryable") is not True
                    or args != {"date": key["date"], "start_time": key["start_time"]}):
                trace_errors.append(f"step {idx}: simulated fault lacks retry flag or matching arguments")
            weather_faults.append(idx)
        previous.append(step)

    final = record.get("final")
    pred_steps = completed["predict_outflow"]
    answer_checks = []
    numeric = 0
    if final is not None and record.get("status") == "FINAL":
        if not steps or steps[-1].get("action") != "final":
            trace_errors.append("accepted answer absent from final action")
        else:
            unedited = json.loads(steps[-1]["raw_output"], parse_float=Decimal).get("final")
            if json.loads(steps[-1]["raw_output"]).get("final") != final:
                trace_errors.append("accepted answer differs from original JSON")
            if pred_steps:
                receipt = observed_by_step[pred_steps[-1]]
                display = receipt["answer_fields"]
                if receipt != record.get("prediction"):
                    trace_errors.append("summary prediction differs from final tool receipt")
                numeric = row_matches(unedited.get("rows"), display["rows"])
                subject = {"model": key["model_name"], "station": key["station"], "date": key["date"],
                           "start_time": key["start_time"], "unit": "人次", "direction": "出站", "source": "A0c"}
                answer_checks.append(all(final.get(k) == v for k, v in subject.items()))
                answer_checks.append([row[0] for row in display["rows"]] == intervals(key["start_time"]))
                answer_checks.append(isinstance(final.get("note"), str) and bool(final["note"].strip()))
    tools = {action for action, order in completed.items() if order}
    predict = pred_steps[-1] if pred_steps else 0
    poi, events, encoding = (completed[t] for t in ("search_poi", "search_events", "encode_context"))
    chain = any(p < e < enc < predict for p in poi for e in events for enc in encoding)
    reversed_search = any(e < p < enc < predict for p in poi for e in events for enc in encoding)
    wants_recovery = bool(record.get("injected_weather"))
    weather_ids = completed["get_weather"]
    if wants_recovery:
        recovery = ("RECOVERED" if len(weather_faults) == 1 and weather_ids and weather_faults[0] < weather_ids[0]
                    else "TRIGGERED_NOT_RECOVERED" if weather_faults else "NOT_TRIGGERED")
    else:
        recovery = "NORMAL"
        if weather_faults:
            trace_errors.append("injected fault in a normal attempt")
    required = REQUIRED.get(case, {"predict_outflow"})
    if case in ("Q5", "Q6", "Q7", "Q8"):
        answer_checks.append(chain or reversed_search)
    acceptance = (record.get("status") == "FINAL" and numeric == 6 and all(answer_checks)
                  and required <= tools and not (trace_errors or source_errors)
                  and (not wants_recovery or recovery == "RECOVERED"))
    config = {field: value for field, value in record.get("config", {}).items() if field != "max_steps"}
    return {"label": label, "case_id": case, "model": record.get("requested_model"),
            "code_prompt_sha256": digest(record.get("sources", {})), "common_generation_sha256": digest(config),
            "prediction_archive_sha256": record.get("asset_identity", {}).get("arms", {}).get(
                key["model_name"], {}).get("test.npz") if key else None,
            "status": record.get("status"), "numeric_windows": numeric, "successful_tools": sorted(tools),
            "missing_tools": sorted(required - tools), "strict_reference_order": chain,
            "core_chain": chain or reversed_search, "recovery": recovery, "six_successful_tools": tools == TOOLS,
            "original_note": final.get("note", "") if isinstance(final, dict) else "",
            "trace_errors": trace_errors, "source_errors": source_errors,
            "mechanical_pass": acceptance, "generation_ids": generation_ids}


def cache_input(usage):
    detail = usage.get("prompt_tokens_details", {})
    for value in (usage.get("cached_tokens"), detail.get("cached_tokens"),
                  usage.get("prompt_cache_hit_tokens")):
        if type(value) is int and 0 <= value <= usage["prompt_tokens"]:
            return value
    return None


def charges(rows):
    totals = defaultdict(Counter)
    errors = []
    running = 0
    unique = set()
    for row in rows:
        request_id, model = str(row["id"]), row["request_model"]
        if request_id in unique:
            errors.append(f"duplicate request ID {request_id}")
        unique.add(request_id)
        i, o = PEAK[model]
        town = datetime.fromisoformat(row["utc"].replace("Z", "+00:00")).astimezone(timezone(timedelta(hours=8)))
        peak_period = town.weekday() < 5 and 8 <= town.hour < 22
        divisor = 1 if peak_period else 2
        if row.get("peak") != peak_period or datetime.fromisoformat(row["beijing_time"]) != town:
            errors.append(f"{request_id}: Beijing time or peak flag differs")
        if row["input_upper"] < row["input_bytes"] + 1024:
            errors.append(f"{request_id}: missing UTF-8 input/framing reservation")
        reserved = i * row["input_upper"] + o * row["max_tokens"]
        if reserved != row["reservation_micros"]:
            errors.append(f"{request_id}: reservation arithmetic differs")
        if running + reserved > LIMIT:
            errors.append(f"{request_id}: budget exceeded at pre-reservation")
        usage = row.get("usage") or {}
        valid_usage = all(type(usage.get(k)) is int and usage[k] >= 0
                          for k in ("prompt_tokens", "completion_tokens"))
        charged = reserved
        period = reserved // divisor
        nominal_period = period
        t = totals[model]
        if valid_usage:
            inp, out = usage["prompt_tokens"], usage["completion_tokens"]
            if inp > row["input_upper"] or out > row["max_tokens"]:
                errors.append(f"{request_id}: usage exceeds reserved token upper bounds")
            charged = i * inp + o * out
            period = charged // divisor
            nominal_period = period
            t["input_tokens"] += inp
            t["output_tokens"] += out
            cached = cache_input(usage)
            if cached is None:
                t["cache_usage_unknown"] += 1
            else:
                t["cached_input_tokens"] += cached
                period = (i * (inp - cached) + (i // 10) * cached + o * out) // divisor
        else:
            t["unknown_usage"] += 1
        if row["budget_micros"] != charged:
            errors.append(f"{request_id}: conserved peak charge differs")
        if row.get("period_micros") != period:
            errors.append(f"{request_id}: peak/valley estimate differs")
        running += charged
        t["requests"] += 1
        t["peak_micros"] += charged
        t["period_micros"] += period
        t["period_no_cache_micros"] += nominal_period
        t["peak_period_requests"] += int(peak_period)
        t["status_" + str(row["status"])] += 1
        if row.get("returned_model"):
            t["alias_" + row["returned_model"]] += 1
    return {"by_model": {name: dict(stats) for name, stats in totals.items()},
            "budget_cap_micros": LIMIT, "charged_peak_micros": running, "remaining_micros": LIMIT - running,
            "errors": errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--attempts", required=True, type=Path)
    parser.add_argument("--ledger", required=True, type=Path)
    parser.add_argument("--references", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    refs = read_json(args.references)["references"] if args.references else {}
    rows = read_json(args.ledger)
    rows = rows if isinstance(rows, list) else rows["requests"]
    indexed = {str(row["id"]): row for row in rows}
    files = sorted(args.attempts.glob("*.json"))
    final_paths = [path for path in files if not path.name.endswith(".progress.json")]
    final_texts = [read_json(path) for path in final_paths]
    records = [r for r in final_texts if isinstance(r, dict) and "steps" in r and "generations" in r]
    attempts = [verify_attempt(record, refs, indexed) for record in records]
    complete = {record["label"] for record in records}
    partials = []
    for path in files:
        if not path.name.endswith(".progress.json"):
            continue
        partial = read_json(path)
        if not isinstance(partial, dict) or partial.get("label") in complete:
            continue
        trace_errors, generation_ids = [], []
        for idx, generation in enumerate(partial.get("generations", []), 1):
            verify_requests(partial, generation, idx, indexed, trace_errors, generation_ids)
        partials.append({"label": partial["label"], "recorded_generations": len(partial.get("generations", [])),
                         "generation_ids": generation_ids, "trace_errors": trace_errors})
    coverage_errors = []
    request_refs = [request_id for item in [*attempts, *partials] for request_id in item["generation_ids"]]
    if any(count != 1 for count in Counter(request_refs).values()):
        coverage_errors.append("ledger request reused for multiple generation steps")
    unmatched_rows = [row for row in rows if str(row["id"]) not in set(request_refs)]
    if any(row["status"] == "OK" for row in unmatched_rows):
        coverage_errors.append("completed cloud requests lack the recorded generation")
    batches = defaultdict(list)
    for attempt in attempts:
        case = attempt["case_id"]
        if case in REQUIRED and attempt["recovery"] == "NORMAL":
            prefix = attempt["label"].removesuffix("-" + case)
            batches[prefix].append(attempt)
    batch_summary = {}
    for label, batch in batches.items():
        ids = [attempt["case_id"] for attempt in batch]
        identities = {(attempt["model"], attempt["code_prompt_sha256"], attempt["common_generation_sha256"])
                      for attempt in batch}
        batch_summary[label] = {"case_count": len(ids), "full_original_roster": set(ids) == REQUIRED.keys(),
                                "one_model_code_prompt_and_generation": len(identities) == 1,
                                "mechanical_passes": sum(item["mechanical_pass"] for item in batch)}
    result = {"attempts": attempts, "incomplete_attempts": partials, "batches": batch_summary,
              "budget": charges(rows),
              "archive_references_used": bool(refs),
              "unmatched_failure_labels": [row["label"] for row in unmatched_rows], "errors": coverage_errors}
    outcome = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        args.out.write_text(outcome + "\n", encoding="utf-8")
    else:
        print(outcome)
    return bool(coverage_errors or result["budget"]["errors"] or
                any(item["trace_errors"] or item.get("source_errors") for item in [*attempts, *partials]))


if __name__ == "__main__":
    raise SystemExit(main())
