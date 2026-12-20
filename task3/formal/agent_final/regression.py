"""Offline engineering regression against the authorized archive views."""

import argparse
from task3.formal.agent_final.run import CASES, ArchiveTools, FinalAgent, load_assets, read_json
from task3.formal.react_agent_student import require


def check(options):
    facts, predictions, registry, _ = load_assets(options, "test", ("H", "SE"))
    keys = []
    cases = read_json(CASES)
    for name in ("Q1", "Q2", "Q3", "Q4", "Q5", "Q6", "Q7", "Q8"):
        case = cases[name]
        tool = ArchiveTools(model_name=case["model"], registry=registry, split="test",
                            predictor=None, archives=predictions, **facts)
        tool.bind(tool.parse_request(case["question"]))
        keys.append(tool.key)
    require(keys[1]["station"] == 2009 and keys[2]["station"] == 1322, "SIMILAR_STATION_NAMES")

    observed = {}
    se = ArchiveTools(model_name="SE", registry=registry, split="test", predictor=None,
                      archives=predictions, allow_timeout=True, **facts)
    agent = FinalAgent(se, None, "", 12)
    require(agent.max_steps == 12, "COMPLEX_TURN_LIMIT")
    for name, expected in (("Q5", "unlisted"), ("Q6", "positive_gate"), ("Q7", "zero_gate")):
        se.bind(se.parse_request(cases[name]["question"]))
        k = se.key
        result = agent.act("encode_context", {"station": k["station"], "date": k["date"]})
        require(result["activity_state"] == expected and result["station_used"], "ACTIVITY_STATE")
        observed[name] = {"activity_state": expected, "gate": result["gate"]}
    # Fixture removes just one day's in-memory activity metadata. Source files stay untouched.
    k = se.key
    se.days = {date: data for date, data in se.days.items() if date != se.d}
    unavailable = agent.act("search_events", {"date": k["date"]})
    encoding = agent.act("encode_context", {"station": k["station"], "date": k["date"]})
    require(unavailable["status"] == "UNAVAILABLE" and encoding["activity_state"] == "unavailable"
            and encoding["gate"] is None, "MISSING_ACTIVITY_STATE")
    weather_key = {"date": k["date"], "start_time": k["start_time"]}
    first = agent.act("get_weather", weather_key)
    second = agent.act("get_weather", weather_key)
    require(first["status"] == "RETRYABLE_TIMEOUT" and first["injected"] and second["status"] == "OK",
            "SIMULATED_TOOL_TIMEOUT")
    wrong_station = {"station": 2009}
    try:
        agent.act("search_poi", wrong_station)
    except ValueError as exc:
        require(str(exc) == "KEY", "WRONG_STATION_DIAGNOSTIC")
    else:
        raise ValueError("WRONG_STATION_ACCEPTED")
    return {"status": "PASS", "keys": keys, "real_archive_states": observed,
            "engineering_only": {"missing_activity": "UNAVAILABLE", "weather_injection": "RETRYABLE_TIMEOUT",
                                 "second_direct_weather_call": "OK", "wrong_station_rejected": True}}


if __name__ == "__main__":
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("teacher", "data", "text", "runs", "confirmed"):
        parser.add_argument("--" + name, type=Path, required=True)
    print(json.dumps(check(parser.parse_args()), ensure_ascii=False, indent=2))
