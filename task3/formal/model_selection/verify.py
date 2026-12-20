"""Recompute an independent review from the frozen, sanitized evidence directory."""

import argparse
from collections import Counter
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import median


TOOL_ARGS = {
    "search_poi": ("station",),
    "search_events": ("date",),
    "encode_context": ("station", "date"),
    "predict_outflow": ("station", "date", "start_time", "model_name"),
    "get_weather": ("date", "start_time"),
    "train_model": ("model_name",),
}
PUBLIC_FIELDS = {
    "search_poi": ("status", "name", "counts", "source"),
    "search_events": ("status", "items", "scope"),
    "encode_context": ("status", "station_used", "station_dimension", "event_dimension",
                       "event_used", "activity_state", "gate"),
    "predict_outflow": ("status", "answer_fields", "history_windows", "weather_used", "inputs"),
    "train_model": ("status", "mode", "model", "new_fit"),
}
SLOTS = ("16:00", "16:30", "17:00", "17:30", "18:00", "18:30", "19:00")
WINDOWS = [f"{left}-{right}" for left, right in zip(SLOTS, SLOTS[1:])]
STATIONS = {"P": 753, "Z": 2041}
RATES = {"ecnu-plus": (160, 640), "ecnu-max": (600, 2400)}
REQUEST_CAP = 48
CREDIT_CAP = Decimal(200)


def check(condition, where, detail):
    if not condition:
        raise AssertionError(f"{where} | {detail}")


def digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def object_from_pairs(pairs):
    output = {}
    for key, value in pairs:
        if key in output:
            raise ValueError(f"Duplicate JSON key {key!r}")
        output[key] = value
    return output


def bad_constant(value):
    raise ValueError(f"Non-JSON constant {value!r}")


def parse(text, *, decimal=False):
    options = {"object_pairs_hook": object_from_pairs, "parse_constant": bad_constant}
    if decimal:
        options["parse_float"] = Decimal
    return json.loads(text, **options)


def typed_match(left, right):
    return type(left) is type(right) and left == right


def response_stats(response, where, model):
    usage = response.get("usage")
    if usage:
        inputs = usage["prompt_tokens"]
        outputs = usage["completion_tokens"]
        check(all(type(n) is int and n >= 0 for n in (inputs, outputs)), where, "invalid token counts")
        check(usage["total_tokens"] == inputs + outputs, where, "token total")
    else:
        inputs = outputs = None
    credits = None
    if model in RATES:
        check(response["request_model"] == model, where, "request model")
        if usage:
            input_rate, output_rate = RATES[model]
            credits = Decimal(inputs * input_rate + outputs * output_rate) / 1_000_000
            check(Decimal(str(response["budget_credits"])) == credits, where, "token cost")
    return {"request_id": response.get("id"), "label": response.get("label"),
            "model": response.get("returned_model"), "status": response["status"], "finish": response.get("finish"),
            "input_tokens": inputs, "output_tokens": outputs,
            "credits": credits, "seconds": response.get("seconds")}


def verify_public(action, receipt, public, step_number, where):
    check(public.get("step") == step_number, where, "feedback step index")
    check(public.get("status") == receipt.get("status"), where, "feedback receipt status")
    if receipt["status"] != "OK" or action == "get_weather":
        # Weather and failure feedback can select a subset of receipt fields.
        for key, value in public.items():
            if key != "step":
                check(key in receipt and typed_match(value, receipt[key]), where, f"feedback {key}")
        return
    expected = {key: receipt[key] for key in PUBLIC_FIELDS[action]}
    expected["step"] = step_number
    if action == "encode_context":
        expected["encoder_name"] = receipt["encoder"]["model"]
        expected["cache_reused"] = bool(receipt["encoder"]["station_artifact"] and receipt["encoder"]["event_artifact"])
    check(public == expected, where, "dispatched receipt differs from its model-visible projection")


def verify_forecast(receipt, key, where):
    fields = receipt["answer_fields"]
    expected = {"station": key["station"], "date": key["date"], "model": key["model_name"],
                "direction": "出站", "unit": "人次", "source": "A0c"}
    check(set(fields) == set(expected) | {"rows"}, where, "forecast answer schema")
    check(all(typed_match(fields[k], v) for k, v in expected.items()), where, "forecast answer key")
    check([row[0] for row in fields["rows"]] == WINDOWS, where, "six ordered half-hour windows")
    full = receipt["full_values"]
    check(len(full) == len(WINDOWS), where, "full-precision forecast length")
    for (window, published), value in zip(fields["rows"], full):
        published = Decimal(str(published))
        check(published.is_finite() and published.as_tuple().exponent == -1 and
              Decimal(str(value)).quantize(Decimal("0.1")) == published, where, f"display rounding {window}")
    return fields


def final_fields(raw_text, final, forecast):
    if not isinstance(final, dict):
        return False, [], False
    chinese_note = isinstance(final.get("note"), str) and bool(re.search(r"[\u3400-\u9fff]", final["note"]))
    if forecast is None:
        return False, [], chinese_note
    raw_final = parse(raw_text, decimal=True)["final"]
    row_result = []
    rows = final.get("rows")
    if isinstance(rows, list) and len(rows) == 6:
        for display, exact, expected in zip(rows, raw_final["rows"], forecast["rows"]):
            row_result.append(isinstance(display, list) and len(display) == 2 and
                              display == expected and isinstance(exact[1], Decimal) and
                              exact[1].as_tuple().exponent == -1)
    keys = {k: typed_match(final.get(k), forecast[k]) for k in forecast if k != "rows"}
    correct_schema = set(final) == set(forecast) | {"note"}
    return correct_schema and all(keys.values()), row_result, chinese_note


def verify_session(trace, context, frozen, model, case, language_reviews, followup=None):
    label = f"{model}-{case}" + ("-followup" if followup else "")
    check((trace["label"], trace["model"], trace["case_id"]) == (label, model, case), label, "trace identity")
    key = {"station": STATIONS[case], "date": "2017-07-28", "start_time": "16:00", "model_name": "SE"}
    check(trace["key"] == key and type(trace["key"]["station"]) is int, label, "frozen case key")
    check(context["cases"]["cases"][case]["station"] == key["station"], label, "case context station")
    check(trace["question"] == context["cases"]["cases"][case]["question"], label, "frozen question")
    check(re.fullmatch(r"[0-9a-f]{64}", trace["request"]), label, "request identifier form")
    frozen_utc = followup["frozen_utc"] if followup else frozen["frozen_utc"]
    check(datetime.fromisoformat(frozen_utc) <= datetime.fromisoformat(trace["started_utc"]) <=
          datetime.fromisoformat(trace["completed_utc"]), label, "freeze/run timestamp order")
    generations = trace["generations"]
    steps = trace["steps"]
    check(0 < len(generations) == len(steps) <= frozen["max_generations"], label, "bounded turn/dispatch count")
    feedback = []
    history = []
    responses = []
    successful = []
    receipts_by_id = {}
    repeated_receipts = []
    error_steps = []
    recovery_steps = []
    premature = []
    predictions = []
    latest_encoding = None
    core_prediction_step = None
    teacher_prediction_step = None
    accepted_final = None
    last_proposal = None
    final_checks = []
    for i, (generation, step) in enumerate(zip(generations, steps), 1):
        where = f"{label}/{i}"
        messages = generation["messages"]
        response = generation["response"]
        check([m["role"] for m in messages] == ["system", "user"], where, "unexpected message roles")
        prompt = messages[0]["content"]
        if followup:
            check(prompt.strip() == followup["prompt"].strip(), where, "follow-up prompt differs from plan")
        else:
            check(digest(prompt) == context["prompt_sha256"] or
                  digest(prompt + "\n") == context["prompt_sha256"], where, "frozen system prompt")
        user = parse(messages[1]["content"])
        check(user == {"key": key, "question": trace["question"], "observations": feedback}, where, "prior feedback sequence")
        check(step["step"] == i, where, "dispatch sequence number")
        responses.append(response_stats(response, where, model))
        if model in RATES:
            check(response["label"] == where and response["max_tokens"] == context["parameters"]["max_tokens"],
                  where, "service generation label or limit")
        check(response.get("tool_calls") == [], where, "comparison must use the common text protocol")
        raw = response.get("content")
        check(step.get("raw_output") == raw, where, "response text differs from dispatch input")
        parse_error = None
        try:
            parsed = parse(raw)
        except (TypeError, ValueError) as error:
            parsed = None
            parse_error = str(error)
        check(step.get("raw_json") == parsed, where, "independent JSON differs from stored JSON")
        action = step["action"]
        args = step.get("arguments")
        receipt = step["observation"]
        status = receipt["status"]
        history.append({"step": i, "action": action, "status": status, "arguments": args,
                        "receipt_id": receipt.get("receipt_id")})
        offered_tool = isinstance(parsed, dict) and set(parsed) == {"action", "arguments"}
        offered_final = isinstance(parsed, dict) and set(parsed) == {"final"}
        if offered_tool:
            check(action == parsed["action"] and args == parsed["arguments"], where, "model action differs from dispatch")
        if action in TOOL_ARGS and status == "OK":
            check(offered_tool and response["status"] == "OK", where, "successful tool lacks a valid generation")
            expected_args = {name: key[name] for name in TOOL_ARGS[action]}
            check(isinstance(args, dict) and args.keys() == expected_args.keys() and
                  all(typed_match(args[k], v) for k, v in expected_args.items()), where, "tool arguments differ from case")
            rid = receipt["receipt_id"]
            check(re.fullmatch(r"[0-9a-f]{16}", rid), where, "tool receipt identifier form")
            if rid in receipts_by_id:
                first_step, first_action, first_args, first_receipt = receipts_by_id[rid]
                check((action, args, receipt) == (first_action, first_args, first_receipt),
                      where, "one receipt identifier reused for different action, arguments, or payload")
                repeated_receipts.append({"first_step": first_step, "repeated_step": i, "receipt_id": rid})
            else:
                receipts_by_id[rid] = (i, action, args, receipt)
            check(receipt["key"] == key and receipt["request"] == trace["request"], where, "tool receipt belongs to another case/request")
            pending = [err for err in error_steps if err["action"] == action and err["step"] not in
                       {item["error_step"] for item in recovery_steps}]
            recovery_steps.extend({"error_step": err["step"], "retry_step": i, "action": action} for err in pending)
            if action == "encode_context":
                enabled = case == "P"
                check(receipt["gate"] == context["cases"]["cases"][case]["gate"] and
                      receipt["activity_state"] == ("positive_gate" if enabled else "zero_gate") and
                      receipt["station_used"] is True and receipt["event_used"] is enabled and
                      receipt["station_dimension"] == receipt["event_dimension"] == 512, where, "encoding cache semantics")
                latest_encoding = receipt
            if action == "predict_outflow":
                forecast = verify_forecast(receipt, key, where)
                expected_inputs = ["history", "calendar", "HA", "POI"] + (["activity"] if case == "P" else [])
                check(receipt["inputs"] == expected_inputs and receipt["weather_used"] is False and
                      receipt["history_windows"] == 12, where, "actual forecast inputs")
                predictions.append((i, receipt, forecast))
                ordered_chain = core_before_prediction(successful)
                if ordered_chain is None:
                    premature.append(i)
                else:
                    core_prediction_step = i
                    if ordered_chain:
                        teacher_prediction_step = i
                if latest_encoding is not None:
                    check(all(receipt[k] == latest_encoding[k] for k in ("gate", "activity_state")), where, "forecast/encoding state differs")
            successful.append(action)
        elif offered_final:
            check(action == "final", where, "model final differs from dispatch")
            forecast = predictions[-1][2] if predictions else None
            last_proposal = raw
            fields_match, windows_match, chinese_note = final_fields(raw, parsed["final"], forecast)
            final_checks.append({"step": i, "fixed_fields_match": fields_match, "six_windows_match": windows_match,
                                 "has_chinese_note": chinese_note, "has_forecast_receipt": forecast is not None,
                                 "status": status})
            valid = fields_match and windows_match == [True] * 6 and chinese_note
            if status == "FINAL":
                check(i == len(steps), where, "accepted final should end session")
                check(valid, where, "accepted final fails independent fixed-field, window, or note check")
                accepted_final = parsed["final"]
            else:
                check(not valid, where, "independently valid final was rejected")
                error_steps.append({"step": i, "action": action, "status": status, "detail": receipt["error"]})
                if forecast is None and chinese_note:
                    expected_error = "FINAL_NEEDS_FORECAST_RECEIPT"
                    check(receipt["error"] == expected_error, where, "missing forecast rejection reason")
                if forecast is None and not chinese_note:
                    check(receipt["error"] == "FINAL_FIELDS", where, "invalid final structure rejection reason")
        else:
            check(status not in ("OK", "FINAL"), where, "invalid action accepted")
            if parse_error is not None:
                check(receipt["error"] == parse_error, where, "JSON parser error disagrees")
            error_steps.append({"step": i, "action": action, "status": status, "detail": receipt["error"]})
        if i < len(steps):
            next_user = parse(generations[i]["messages"][-1]["content"])
            next_feedback = next_user["observations"]
            check(len(next_feedback) == len(feedback) + 1 and next_feedback[:-1] == feedback,
                  where, "next message lacks exactly the dispatched feedback")
            sent = next_feedback[-1]
            check(sent["action"] == action and sent.get("arguments") == args, where, "next message action/argument binding")
            check(set(sent) == {"action", "arguments", "observation"}, where, "feedback envelope")
            verify_public(action, receipt, sent["observation"], i, where)
            feedback.append(sent)
    check(trace["final"] == accepted_final, label, "stored final differs from verified raw final")
    check((trace["status"] == "FINAL") == (accepted_final is not None), label, "final session status")
    check(trace["prediction"] == (predictions[-1][1] if predictions else None), label, "stored prediction differs from last successful receipt")
    chain = accepted_final is not None and bool(predictions) and core_prediction_step == predictions[-1][0]
    teacher = chain and teacher_prediction_step == predictions[-1][0]
    # The independent language reading belongs to the private evidence directory.
    language_review = language_reviews[label]
    materially_faithful = language_review["materially_faithful"]
    if accepted_final is not None:
        check(digest(accepted_final["note"]) == language_review["accepted_note_sha256"], label, "reviewed text changed")
    elif last_proposal:
        check(digest(last_proposal) == language_review["rejected_reply_sha256"], label, "reviewed rejected proposal changed")
    return {"generations": len(generations), "observations_forwarded": len(feedback),
            "tool_actions": sum(step["action"] in TOOL_ARGS for step in history),
            "successful_actions": len(successful), "errors": error_steps, "recovered_errors": recovery_steps,
            "repeated_receipts": repeated_receipts,
            "premature_predictions": premature,
            "corrected_premature_predictions": [step for step in premature if core_prediction_step and core_prediction_step > step],
            "verified_core_chain": chain, "verified_teacher_order": teacher,
            "first_prediction_after_required_checks": bool(predictions) and not premature,
            "turns": history, "final_checks": final_checks,
            "accepted_values": accepted_final["rows"] if accepted_final else None,
            "language_manually_reviewed": True, "materially_faithful": materially_faithful,
            "usable": chain and materially_faithful,
            "session_seconds": trace["seconds"], "responses": responses}


def core_before_prediction(actions):
    """Return teacher-order existence or None for no ordered prerequisite chain."""
    pois = [i for i, name in enumerate(actions) if name == "search_poi"]
    events = [i for i, name in enumerate(actions) if name == "search_events"]
    encodings = [i for i, name in enumerate(actions) if name == "encode_context"]
    orders = [poi < event for poi in pois for event in events for enc in encodings if max(poi, event) < enc]
    return any(orders) if orders else None


def verify_smokes(root):
    results = {}
    for model in RATES:
        wrong = load(root / f"smoke-{model}.json")
        check(all(turn["options"] == {} and not turn["reply"]["tool_calls"] for turn in wrong["native"]),
              model, "superseded mislabeled native smoke changed")
        first, second = load(root / f"smoke-{model}-native.json")["native"]
        check(first["options"] == second["options"], model, "native options changed")
        options = first["options"]
        check(options["tool_choice"] == "auto" and len(options["tools"]) == 1 and
              options["tools"][0]["function"]["name"] == "lookup_card", model, "native tool declaration")
        reply = first["reply"]
        native = reply["tool_calls"]
        check(reply["status"] == "OK" and reply["finish"] == "tool_calls" and len(native) == 1,
              model, "first reply must emit one native tool call")
        call = native[0]
        check(call["type"] == "function" and bool(call["id"]), model, "native function identity")
        actual = {"action": call["function"]["name"], "arguments": parse(call["function"]["arguments"])}
        check(actual == {"action": "lookup_card", "arguments": {"card": "A1"}} == first["action"],
              model, "native call dispatch differs from request")
        seen_receipt = parse(first["observation"])
        check(seen_receipt == {"card": "A1", "color": "绿色"}, model, "card receipt")
        expected_messages = first["messages"] + [
            {"role": "assistant", "content": reply["content"], "tool_calls": native},
            {"role": "tool", "tool_call_id": call["id"], "content": first["observation"]},
        ]
        check(second["messages"] == expected_messages, model, "assistant/tool-call ID or content propagation")
        second_reply = second["reply"]
        check(second_reply["status"] == "OK" and second_reply["finish"] == "stop" and
              second_reply["tool_calls"] == [] and "A1" in second_reply["content"] and "绿色" in second_reply["content"],
              model, "native terminal answer")
        results[model] = {"tool_call_id": call["id"], "answer": second_reply["content"],
                          "responses": [response_stats(t["reply"], f"native {model}", model) for t in (first, second)]}
    first, second = load(root / "smoke-qwen.json")["text"]
    check(parse(first["reply"]["content"]) == first["action"] ==
          {"action": "lookup_card", "arguments": {"card": "A1"}}, "qwen smoke", "text action")
    check(second["messages"] == first["messages"] + [
        {"role": "assistant", "content": first["reply"]["content"]},
        {"role": "user", "content": "工具回执：" + first["observation"]},
    ], "qwen smoke", "text feedback")
    try:
        terminal = parse(second["reply"]["content"])
    except ValueError:
        terminal = None
    results["qwen_text"] = {"json_terminal": isinstance(terminal, dict) and "final" in terminal,
                            "answer": second["reply"]["content"]}
    return results


def verify_ledger(source, traces, *, partial):
    root = source / "traces"
    ledger = load(source / "ledger.json")
    responses = [gen["response"] for trace in traces for gen in trace["generations"] if "id" in gen["response"]]
    for model in RATES:
        for suffix in ("", "-native"):
            smoke = load(root / f"smoke-{model}{suffix}.json")
            responses.extend(turn["reply"] for turns in smoke.values() for turn in turns)
    by_id = {response["id"]: response for response in responses}
    check(len(by_id) == len(responses), "ledger", "duplicate trace response ID")
    check(0 < len(ledger) <= REQUEST_CAP, "ledger", "school request cap exceeded")
    if not partial:
        check(ledger[-1]["id"] == "39" and len(by_id) == len(ledger), "ledger", "incomplete request coverage")
    total = Decimal(0)
    previous_end = None
    reservation_peak = Decimal(0)
    stats = {}
    for sequence, row in enumerate(ledger, 1):
        where = f"ledger {sequence}"
        check(row["id"] == f"{sequence:02d}", where, "request sequence gap")
        if row["id"] in by_id:
            response = by_id[row["id"]]
            covered = {k: v for k, v in response.items() if k not in ("content", "tool_calls")}
            check(all(row[k] == v for k, v in covered.items()), where, "metadata differs from recorded response")
        elif not partial:
            raise AssertionError(f"{where} has no matching response trace")
        model = row["request_model"]
        measured = response_stats(row, where, model)
        check(row["status"] == "OK" and row["http_status"] == 200 and measured["credits"] is not None,
              where, "request failed or its usage is missing")
        input_rate, output_rate = RATES[model]
        reserved = Decimal((row["input_bytes"] + 512) * input_rate + row["max_tokens"] * output_rate) / 1_000_000
        check(reserved == Decimal(str(row["reservation_peak_credits"])), where, "reservation arithmetic")
        reservation_peak = max(total + reserved, reservation_peak)
        check(total + reserved <= CREDIT_CAP, where, "estimated history plus reservation exceeds cap")
        total += measured["credits"]
        start = Decimal(str(datetime.fromisoformat(row["utc"]).timestamp()))
        if previous_end is not None:
            check(start >= previous_end, where, "school requests overlap at logged resolution")
        previous_end = start + Decimal(str(row["seconds"]))
        phase = "smoke" if row["label"].startswith("smoke-") else "followup" if "-followup/" in row["label"] else "comparison"
        entry = stats.setdefault(phase, {"requests": 0, "input_tokens": 0, "output_tokens": 0, "credits": Decimal(0)})
        entry["requests"] += 1
        entry["input_tokens"] += measured["input_tokens"]
        entry["output_tokens"] += measured["output_tokens"]
        entry["credits"] += measured["credits"]
    check(total <= CREDIT_CAP, "ledger", "estimated total exceeds cap")
    return {"requests": len(ledger), "request_cap": REQUEST_CAP, "estimated_credits": total,
            "credit_cap": CREDIT_CAP, "peak_history_plus_reservation": reservation_peak,
            "phases": stats, "http_errors": 0, "matched_response_metadata": len(by_id)}


def compare_direct_receipts(root, results):
    direct = load(root / "direct.json")
    for case in STATIONS:
        receipt = direct[case]["predict_outflow"]
        fields = verify_forecast(receipt, receipt["key"], f"direct/{case}")
        check(receipt["key"]["station"] == STATIONS[case], f"direct/{case}", "station key")
        for name, run in results.items():
            if name.endswith(f"-{case}") or name.endswith(f"-{case}-followup"):
                actual = run["accepted_values"]
                check(actual is None or actual == fields["rows"], name, "six windows differ from earlier direct receipt")
        weather = direct[case]["get_weather"]
        check(weather["used"] is False and weather["forecast_available"] is False and
              "retrospective observations" in weather["source"], f"direct/{case}", "weather provenance or use")
    return {case: direct[case]["predict_outflow"]["answer_fields"]["rows"] for case in direct}


def summarize(results, frozen):
    summary = {}
    for model in frozen["model_order"]:
        runs = [results[f"{model}-{case}"] for case in frozen["case_order"] if f"{model}-{case}" in results]
        if not runs:
            continue
        replies = [r for run in runs for r in run["responses"]]
        costs = [r["credits"] for r in replies if r["credits"] is not None]
        summary[model] = {"sessions": len(runs), "usable_sessions": sum(r["usable"] is True for r in runs),
                          "generations": sum(r["generations"] for r in runs),
                          "tool_actions": sum(r["tool_actions"] for r in runs),
                          "successful_actions": sum(r["successful_actions"] for r in runs),
                          "errors": sum(len(r["errors"]) for r in runs),
                          "status_counts": dict(Counter(r["status"] for r in replies)),
                          "input_tokens": sum(r["input_tokens"] or 0 for r in replies),
                          "output_tokens": sum(r["output_tokens"] or 0 for r in replies),
                          "credits": sum(costs, Decimal(0)) if costs else None,
                          "median_generation_seconds": median(r["seconds"] for r in replies if r["seconds"] is not None)}
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--partial", action="store_true", help="audit complete traces present while recording continues")
    args = parser.parse_args()
    source = args.path
    frozen = load(source / "frozen-comparison.json")
    language_reviews = load(source / "language-review.json")
    root = source / "traces"
    context = load(root / "run-context.json")
    check(frozen["profile"] == context["comparison"] == "teacher-order-v1", "comparison", "profile mismatch")
    check(frozen["sha256"]["prompt.txt"] == context["prompt_sha256"], "comparison", "context system prompt hash")
    check(frozen["max_generations"] == context["parameters"]["max_steps"] == 8, "comparison", "step limit")
    results = {}
    traces = []
    for model in frozen["model_order"]:
        for case in frozen["case_order"]:
            label = f"{model}-{case}"
            path = root / f"{label}.json"
            if args.partial and not path.exists():
                continue
            trace = load(path)
            results[label] = verify_session(trace, context, frozen, model, case, language_reviews)
            traces.append(trace)
    followup = None
    followup_path = root / "ecnu-plus-P-followup.json"
    if followup_path.exists() or not args.partial:
        plan = load(root / "followup-plan.json")
        baseline = traces[0]["generations"][0]["messages"][0]["content"]
        check(plan["question_case"] == "P" and plan["baseline_prompt_sha256"] == context["prompt_sha256"] and
              plan["prompt"].strip() == baseline.strip() + "\n" + plan["added_instruction"].strip(),
              "follow-up", "only the frozen instruction addition may change")
        trace = load(followup_path)
        check(datetime.fromisoformat(traces[-1]["completed_utc"]) <= datetime.fromisoformat(plan["frozen_utc"]),
              "follow-up", "comparison must finish before follow-up freeze")
        followup = verify_session(trace, context, frozen, "ecnu-plus", "P", language_reviews, plan)
        traces.append(trace)
    all_results = dict(results)
    if followup:
        all_results["ecnu-plus-P-followup"] = followup
    ledger = verify_ledger(source, traces, partial=args.partial) if (source / "ledger.json").exists() or not args.partial else None
    print(json.dumps({"sessions": results, "comparison": summarize(results, frozen), "followup": followup,
                      "direct_receipt_values": compare_direct_receipts(root, all_results),
                      "smoke": verify_smokes(root), "ledger": ledger}, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
