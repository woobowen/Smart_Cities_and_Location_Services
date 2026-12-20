"""Reconcile saved model JSON with real tool receipts. Export only session-level evidence."""

from __future__ import annotations

import argparse
from collections import Counter
from decimal import Decimal
import json
from pathlib import Path

from task3.formal.react_agent_student import digest, hash_file, require, save_json


def check(path, config):
    record = json.loads(path.read_text(encoding="utf-8"))
    require(record["run_id"] == digest(config), "SESSION_SOURCE")
    original = record["audit"]
    raw = record.get("raw")
    if raw is None:
        require(original["status"] in ("INTERRUPTED", "BLOCKED_MODEL"), "MISSING_RAW")
        return dict(original, source_sha256=hash_file(path), trace=[])
    actions = raw["steps"]
    require(len(actions) <= 8 and [r["step"] for r in actions] == list(range(1, len(actions) + 1)),
            "STEP_BUDGET")
    scope_ok = True
    for step in actions:
        parsed = step.get("raw_output")
        if parsed is not None and step["raw_json"] is not None:
            require(json.loads(parsed) == step["raw_json"], "RAW_JSON_IDENTITY")
        obs = step["observation"]
        if "receipt_id" in obs:
            claim = obs.copy()
            receipt_id = claim.pop("receipt_id")
            scope_ok &= (receipt_id == digest(claim)[:16] and obs["request"] == raw["request"]
                         and obs["key"] == raw["key"])
    final_step = actions[-1] if actions and actions[-1]["action"] == "final" and (
        actions[-1]["observation"]["status"] in ("FINAL", "FINAL_UNAVAILABLE")) else None
    require((final_step is not None) == (raw["final"] is not None), "FINAL_TRACE")
    if final_step is not None:
        require(json.loads(final_step["raw_output"])["final"] == raw["final"], "RAW_FINAL_IDENTITY")
    prediction = raw["prediction"]
    note_present = bool((raw["final"] or {}).get("note", "").strip())
    correct, horizon_matches = 0, 0
    if prediction and raw["final"]:
        # Use printed decimals from the unedited LLM answer and the actual displayed tool values.
        visible_final = json.loads(final_step["raw_output"], parse_float=Decimal)["final"]
        response = visible_final.get("rows", [])
        expected = prediction["answer_fields"]["rows"]
        if len(response) == len(expected) == 6:
            for displayed, reference in zip(response, expected, strict=True):
                if len(displayed) == 2 and len(reference) == 2:
                    horizon_matches += displayed[0] == reference[0]
                    if type(displayed[1]) in (int, Decimal):
                        correct += Decimal(displayed[1]) == Decimal(str(reference[1]))
    require(correct == original["numeric_matches"] and scope_ok == original["request_scope"],
            "INDEPENDENT_AUDIT_DIFFERENCE")
    # Do not propagate individual station-time outputs, weather values, counts, or the question text.
    trace = [{"step": row["step"], "action": row["action"], "status": row["observation"]["status"],
              "retryable": row["observation"].get("retryable", False)} for row in actions]
    return dict(original, source_sha256=hash_file(path), trace=trace, independent_matches=correct,
                independent_window_matches=horizon_matches, note_present=note_present)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("public_output", type=Path)
    args = cli.parse_args()
    config = json.loads((args.source / "config.json").read_text(encoding="utf-8"))
    summary = json.loads((args.source / "summary.json").read_text(encoding="utf-8"))
    rows = [check(path, config) for path in sorted(args.source.glob("case-*.json"))]
    require(len(rows) == summary["sessions"] == config["max_sessions"], "CASE_COUNT")
    require(len({(row["id"], row["round"]) for row in rows}) == len(rows), "DUPLICATE_CASE")
    if config["phase"] == "test":
        require({(row["id"], row["round"]) for row in rows} ==
                {(str(i), r) for i in range(1, 9) for r in (1, 2)}, "CASE_ROSTER")
    calls = Counter(action for row in rows for action in row.get("actions", ()) if action and action != "final")
    require(sum(calls.values()) <= len(rows) * 7, "DISPATCH_BUDGET")
    public = {k: v for k, v in summary.items() if k != "cases"}
    public.update(cases=rows, proposed_nonfinal_actions=sum(calls.values()), proposed_tools=dict(calls),
                  independent_source="decimal comparison of the original valid JSON and bound tool receipts",
                  private_config_sha256=hash_file(args.source / "config.json"),
                  private_summary_sha256=hash_file(args.source / "summary.json"))
    args.public_output.parent.mkdir(parents=True, exist_ok=True)
    save_json(args.public_output, public)
    print(f"{len(rows)} sessions verified for available raw receipts")


if __name__ == "__main__":
    main()
