"""Run full-parent live ledger examples and strict structural negatives.

All artifact bytes are local fixtures. Start returns a one-use synthetic
dispatch receipt; the test counts each in-memory execution and never calls a
trainer, predictor, inbound tool or scheduler.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from ledger import Ledger, LedgerError
from plan import TRIGGERS
from resource_policy import fixture_facts
from routes import CurrentPlan, OUTPUTS, QUALIFIERS, output_projection, validate_graph
from test_workload import work_receipt
from test_spatial_support import statement


def fp(text):
    return sha256(text.encode()).hexdigest()


SETS_A = set(("gReg", "aBase", "aStation", "aEvent", "aCal", "aReady", "K.42", "H.42"))
FIT_BYTES = {k: ("toy " + k).encode() for k in ("weights", "validation", "metadata", "metrics")}
EVIDENCE_BYTES = {"evidence": b"synthetic verified artifact"}
EXPECTED_FITS = {"floor": 55, "recommended": 103, "extended": 121}


class Fixture:
    """Simple driver with explicitly different fixture producer and verifier."""

    def __init__(self, root, name, tier="floor", b_route="full", **kwargs):
        self.root = root
        self.name = name
        self.serial = 0
        self.clock = 1000
        self.memo = {}
        self.calls = []
        self.plan = CurrentPlan(tier, b_route=b_route)
        cap = {"seconds": 2000, "ram_bytes": 1000, "batches": 1500000, "disk_bytes": 100000, "temp_bytes": 1000}
        self.limits = {"total": cap, "pools": {key: cap for key in ("A", "tree", "graph", "shared")},
                       "fits": CurrentPlan(tier).budget()["pools"], "reserve_b_seconds": 1}
        self.ledger = Ledger.create(root, name, tier=tier, b_route=b_route, limits=self.limits, now=lambda: self.clock, **kwargs)

    def next(self, op):
        self.serial += 1
        return f"{op}.{self.serial}"

    def alive(self):
        ledger = self.ledger
        self.plan = ledger.plan
        return ledger

    def close(self):
        self.ledger.close()

    def reopen(self):
        self.close()
        self.ledger = Ledger.open(self.root, self.name, now=lambda: self.clock)
        self.plan = self.ledger.plan

    def measure(self):
        self.clock += 1
        device = fp("explicit synthetic CPU")
        expires = 9_000_000_000
        facts = fixture_facts(self.ledger.snapshot()["tier"], self.clock, expires, device)
        receipt = self.ledger.measure(self.next("sample"), fp(self.next("sample-proof")),
                                      self.limits["total"], expires, device=device, facts=facts)
        assert receipt["result"] == "measured", receipt
        return receipt

    def authorize(self, branch, omit=(), *, science=(), expires=None, science_expires=None):
        active = self.alive()
        permissions = set()
        policies = CurrentPlan(active.snapshot()["tier"], b_route=self.plan.b_route)
        for key in list(policies.rows) + list(self.plan.rows):
            policy = (self.plan if key in self.plan.rows else policies).access_policy(key)
            if policy["branch"] == branch:
                permissions.update(policy["permissions"])
        permission_facts = {"eligiblePair", "noPair"}
        permission_facts.update(TRIGGERS[cfg] + "." + cfg for cfg in TRIGGERS)
        permission_facts.update("notTriggered." + cfg for cfg in TRIGGERS)
        permissions.update(("scopeChange", "documentedExit.mix"))
        for cfg in self.plan.reviewed - {"mix"}:
            permissions.update(policies.access_policy("decision." + cfg)["permissions"])
            permissions.update(("notTriggered." + cfg, "documentedExit." + cfg))
        frozen = active.snapshot()["locks"].get(branch, {}).get("manifest_sha256")
        return active.authorize(branch, ((permissions - permission_facts) | set(science)) - set(omit),
                                expires or 9_000_000_000, fp(self.next("issuer")), manifest=frozen,
                                science_expires=science_expires)

    def all_authorized(self):
        for branch in ("A", "B", "shared"):
            self.authorize(branch)
        self.measure()

    def precheck(self, key, role=None):
        return self.ledger.precheck(key, role=(role or self.plan.access_policy(key)["actor"]))

    def reserve(self, key, role=None, cost=None):
        proper = self.plan.access_policy(key)
        return self.ledger.reserve(self.next("reserve"), key, cost, role=(role or proper["actor"]))

    def run(self, key, error=None):
        if key in self.ledger.valid():
            return "already_valid"
        if key in ("aLock", "bLock"):
            branch = key[0].upper()
            return self.freeze(branch)
        if key.startswith("decision."):
            return self.decide(key.split(".", 1)[1], "run")
        rec = self.reserve(key)
        if rec["result"] != "reserved":
            raise AssertionError((key, rec))
        job = rec["job"]
        role = self.plan.access_policy(key)["actor"]
        def execute(_):
            self.calls.append(key)
        if key == "gLive":
            state = self.ledger.snapshot()
            manifest = state["locks"]["A"]["manifest_sha256"]
            def query(receipt, read):
                execute(receipt)
                return read("H.42", state["results"]["H.42"]["id"])
            result, answer = self.ledger.dispatch_g3(self.next("start"), job, query, role=role,
                                                      manifest=manifest)
            assert answer["result"] == "same_run", answer
        else:
            result, _ = self.ledger.dispatch(self.next("start"), job, execute, role=role)
        assert result["result"] == "dispatch_once", result
        self.memo[key] = job
        if error:
            assert self.ledger.fail(self.next("fail"), job, fp(error), terminal=True)["result"] == "failed"
            return "failed"
        actual = FIT_BYTES.copy() if self.plan.rows[key].get("pool") else EVIDENCE_BYTES.copy()
        if key == "aCache":
            actual = {"evidence": b"ok"}
        expected = {name: sha256(body).hexdigest() for name, body in actual.items()}
        def verify(record, hashes):
            return record["key"] == key and record["role"] == role and hashes == expected
        work = work_receipt(job, self.ledger.snapshot()["jobs"][job])
        result = self.ledger.finish(self.next("finish"), job, actual, verify, role=role, work=work,
                                    **statement(self.ledger,key))
        assert result["result"] == "committed", result
        return "committed"

    def freeze(self, branch):
        locks = self.ledger.snapshot()["locks"]
        if branch in locks:
            return "already_valid"
        spec = {key: fp("fixture " + key)
                for key in ("params", "mask", "scorer", "thresholds", "fallback")}
        spec.update(self.ledger.manifest_fields(branch))
        result = self.ledger.freeze(self.next("freeze"), branch, spec)
        assert result["result"] == "frozen", result
        return "frozen"

    def decide(self, cfg, status):
        branch = "B" if cfg in ("mix", "wrong") else "A"
        trigger = "eligiblePair" if cfg == "mix" else TRIGGERS[cfg] + "." + cfg
        untriggered = "noPair" if cfg == "mix" else "notTriggered." + cfg
        self.authorize(branch, science={untriggered if status == "skip" else trigger})
        result = self.ledger.decide(self.next("decision"), cfg, status, fp("decision " + cfg + " " + status),
                                    **statement(self.ledger,cfg,status))
        assert result["result"] == "decided", result
        self.plan = self.ledger.plan
        self.authorize(result["branch"])
        return result["result"]

    def prep(self, targets, omit=()):
        state = self.ledger.snapshot()
        full_candidates = CurrentPlan(state["tier"], outcomes=state["outcomes"], b_route=self.plan.b_route)
        required = set(targets)
        for key in targets:
            required.update(full_candidates.ancestors(key))
        for key in full_candidates.order:
            row = full_candidates.rows[key]
            if key not in required or key in omit or key in self.ledger.valid():
                continue
            if (key == "featureChoice" or row.get("cfg") == "mix") and "mix" not in self.ledger.snapshot()["decisions"]:
                self.decide("mix", "run")
            if not set(self.plan.graph[key]) <= self.ledger.valid():
                continue
            self.run(key)

    def report(self, qualified):
        before = self.ledger.snapshot()
        projected = output_projection(self.plan, self.ledger.valid(), qualified)
        assert before == self.ledger.snapshot(), "projection mutates the ledger"
        return projected

    def fits(self):
        return sum(j["fit"] and j["state"] != "cancelled"
                   for j in self.ledger.snapshot()["jobs"].values())


def denied_call(call, reason):
    try:
        call()
    except (ValueError, LedgerError) as exc:
        assert reason in str(exc), str(exc)
        return str(exc)
    raise AssertionError("expected a rejection")


def cold_and_resume(root):
    results = {}
    f = Fixture(root, "same-parent")
    try:
        f.all_authorized()
        f.authorize("A", {"encoder"})
        f.prep({"aCache", "aBase", "gReg"})
        assert f.precheck("H.42") == "prerequisite"
        assert f.precheck("aScore") == "prerequisite"
        assert not f.ledger.snapshot()["locks"] and f.fits() == 0
        bad_create = denied_call(lambda: Ledger.create(root, "not-a-bridge", limits=f.limits,
                                                      route="numeric"), "full_project_only")
        bad_reopen = denied_call(lambda: Ledger.open(root, f.name, route="numeric"), "full_project_only")
        results["C36"] = {"ready": sorted(f.ledger.valid()), "fits": f.fits(), "locks": 0,
                          "new_numeric": bad_create, "numeric_reopen": bad_reopen}
        caps = f.ledger.snapshot()["revisions"]
        f.reopen()
        assert f.ledger.valid() == {"aCache", "aBase", "gReg"}
        assert f.precheck("H.42") == "permission"
        f.all_authorized()
        f.prep({"K.42"})
        prior_to_student = f.ledger.path.read_bytes()
        before = f.fits()
        assert f.precheck("H.42", role="batch") == "role"
        assert f.run("H.42") == "committed"
        held = f.ledger.snapshot()["results"]["H.42"]
        assert f.reserve("H.42")["result"] == "already_claimed"
        assert f.fits() - before == 1 and f.calls.count("H.42") == 1
        f.reopen()
        f.all_authorized()
        assert f.precheck("H.42") == "already_claimed" and f.ledger.snapshot()["results"]["H.42"] == held
        before_lookup = f.ledger.snapshot()
        hot = f.ledger.lookup("H.42", held["id"], role="student")
        assert hot["result"] == "same_run" and hot["artifacts"] == held["artifacts"]
        assert f.ledger.lookup("H.42", fp("wrong identity"), role="student")["result"] == "no_valid_match"
        assert f.ledger.snapshot() == before_lookup
        results["C38"] = {"H.42_fit_debits": f.fits()-before, "synthetic_starts": f.calls.count("H.42"),
                          "repeat": "already_claimed", "lookup": hot["result"],
                          "lookup_ledger_changes": 0, "same_revisions_after_reopen": caps==f.ledger.snapshot()["revisions"],
                          "recovered_same_handoff_id": held["id"]}
        assert f.ledger.invalidate(f.next("damage"), "H.42", "damaged", fp("lost"))["result"] == "incident"
        after_damage = f.reserve("H.42")["result"]
        assert after_damage == "already_claimed" and f.fits() == before + 1
        assert "H.42" not in f.ledger.valid()
    finally:
        f.close()
    valid_new = f.ledger.path
    actual = valid_new.read_bytes()
    try:
        # Replace only this throwaway fixture, preserving the newer witness.
        valid_new.write_bytes(prior_to_student)
        rolled_back = denied_call(lambda: Ledger.open(root, f.name, now=lambda: f.clock),
                                  "rollback_or_conflict")
    finally:
        valid_new.write_bytes(actual)
    empty = denied_call(lambda: Ledger.create(root, f.name, limits=f.limits), "existing_project")
    failure = Fixture(root, "student-terminal-failure")
    try:
        failure.all_authorized()
        failure.prep({"K.42"})
        assert failure.run("H.42", error="student attempted and failed") == "failed"
        assert failure.reserve("H.42")["result"] == "already_claimed" and failure.calls.count("H.42")==1
        assert failure.fits() == 2 and "H.42" not in failure.ledger.valid()
    finally:
        failure.close()
    assert valid_new.is_file()
    results["C39"] = {"successful_then_lost": after_damage, "started_failed_then_retry": "already_claimed",
                      "new_book_same_project": empty, "stale_same_project_checkpoint": rolled_back}
    return results


def prerequisite_torture(root):
    out = {}
    for missing in ("gReg", "aCal", "aStation", "aEvent", "K.42", "G1b"):
        f = Fixture(root, "without-" + missing)
        try:
            f.all_authorized()
            omitted = {missing}
            if missing == "G1b":
                f.authorize("A", {"G1b"})
                omitted = set()
            f.prep(SETS_A - {"H.42"}, omitted)
            row = f.reserve("H.42")
            assert row["result"] == ("permission" if missing == "G1b" else "prerequisite"), row
            assert "H.42" not in f.memo
            out[missing] = row["result"]
        finally:
            f.close()
    return {"C37": out}


def order_lock_and_student(root):
    f = Fixture(root, "order", tier="extended")
    try:
        f.all_authorized()
        start = f.precheck("aHeldText")
        f.prep({"C.42", "O.42"})
        assert len([c for c in f.calls if c in ("K.42", "H.42", "O.42", "C.42")]) == 4
        early_t = f.precheck("T.42")
        early_held = f.precheck("aScore")
        assert early_t == early_held == start == "prerequisite"
        assert {"H.42", "C.42"} <= f.ledger.valid()
        f.prep({"gHVerify"})
        assert "gHVerify" in f.ledger.valid() and f.precheck("gSEVerify") == "prerequisite"
        assert f.precheck("gPost") == "prerequisite" and f.precheck("gLive") == "prerequisite"
        f.prep({"core9"})
        assert f.fits() == 9
        assert f.precheck("I.42") == "prerequisite"
        assert f.precheck("H.17") == "prerequisite"
        f.prep({"first12"})
        assert f.fits() == 12 and f.precheck("I.42") == "prerequisite"
        f.prep({"aCost", "first17"})
        assert f.fits() == 17 and f.precheck("H.17") == "allowed"
        too_soon = f.ledger.decide(f.next("try-extension"), "Hpast", "run", fp("too soon"))
        assert too_soon["result"] == "prerequisite"
        f.prep({"all33"})
        assert f.fits() == 33
        f.prep(f.plan.ancestors("aLock") - {"gDev"})
        assert "gDev" not in f.ledger.valid() and not f.ledger.snapshot()["locks"]
        proposed = {key: fp("fixture " + key)
                    for key in ("params", "mask", "scorer", "thresholds", "fallback")}
        proposed.update(f.ledger.manifest_fields("A"))
        without_dev = f.ledger.freeze(f.next("no-g2-dev"), "A", proposed)
        assert without_dev["result"] == "prerequisite" and not f.ledger.snapshot()["locks"]
        f.prep({"aLock"})
        assert f.fits() == 45 and f.ledger.snapshot()["locks"]["A"]
        assert f.precheck("aScore") == "prerequisite"
        assert f.precheck("aHeldText", role="batch") == "role"
        f.prep({"gReplay"})
        assert {"aHeldText", "aScore", "gMatch", "gReplay"} <= f.ledger.valid()
        first = f.ledger.snapshot()["results"]["aScore"]["id"]
        assert f.reserve("aScore")["result"] == "already_claimed"
        f.authorize("A", {"generatorQualified"})
        assert f.precheck("gLive") == "permission"
        f.authorize("A")
        assert f.run("gLive") == "committed" and f.calls.count("H.42") == f.calls.count("aScore") == 1
        assert f.fits() == 45
        return {
            "C40": {"first_T_at_early_slot": early_t, "fit_milestones": [9,12,17,33,45],
                    "expansion_early": too_soon["result"]},
            "C41": {"premature_held": start, "premature_score": early_held, "score_once": first,
                    "student_cold_starts": f.calls.count("H.42"), "scoring_starts": f.calls.count("aScore"),
                    "G3_scope": "separate_generator_and_hot_only"},
            "N151-007": {"before": "R2 gDev scientifically locked after aLock, thereby blocking gReplay",
                         "lock_without_gDev": without_dev["result"],
                         "after": {"gDev": "passed before aLock", "gReplay": "committed" if "gReplay" in f.ledger.valid() else "not_valid"}},
        }
    finally:
        f.close()


def missing_branches(root):
    result = {}
    first = Fixture(root, "missing-h25", b_route="development")
    try:
        first.all_authorized()
        first.authorize("B", {"H25"})
        assert first.precheck("bSource") == "permission"
        first.prep({"core9"})
        now = first.report({"A0c"})
        assert now["advanced_validation"]["status"] == "VERIFIED_OUTPUT"
        assert now["basic_intake"]["status"] == now["full_evidence"]["status"] == "GAP_REPORT"
        result["C42"] = {"advanced": now["advanced_validation"]["status"],
                         "basic": now["basic_intake"]["status"], "whole": now["full_evidence"]["status"]}
        first.authorize("B")
        first.prep({"bGap"})
        old = first.ledger.snapshot()["results"]["bTime"]
        dev = first.report({"A0c", "H25"})
        assert dev["basic_development"]["status"] == "VERIFIED_OUTPUT"
        assert dev["basic_confirm"]["status"] == "GAP_REPORT"
        assert all(key not in first.plan.rows for key in ("bLock", "bConfirm", "bSubmit", "bTune", "bGraph"))
        first.authorize("B", {"scopeChange"})
        unapproved = first.ledger.replan(first.next("unauthorized-time"), b_route="time")
        assert unapproved["result"] == "scope_review"
        first.authorize("B")
        upgraded = first.ledger.replan(first.next("road-proved"), b_route="full")
        assert upgraded["result"] == "replanned", upgraded
        assert first.ledger.snapshot()["results"]["bTime"] == old
        first.authorize("B")
        assert first.precheck("bGraph") == "allowed"
        narrow = first.ledger.replan(first.next("only-reviewed-common"), b_route="development")
        assert narrow["result"] == "replanned", narrow
        first.authorize("B")
        assert first.ledger.replan(first.next("restore-full"), b_route="full")["result"] == "replanned"
        first.authorize("B")
        first.prep({"bGraph"})
        distinct = first.ledger.replan(first.next("reject-lost-road-work"), b_route="development")
        assert distinct["result"] == "B_scope_specific_work", distinct
        assert first.ledger.snapshot()["results"]["bTime"] == old
        result["C43"] = {"time_development": dev["basic_development"]["status"],
                         "unapproved_time_upgrade": unapproved["result"],
                         "full_upgrade": upgraded["result"], "same_time_evidence": True,
                         "narrow_with_unchanged_rows": narrow["result"],
                         "narrow_with_claimed_space_specific_row": distinct["result"]}
    finally:
        first.close()
    f = Fixture(root, "basic-p28")
    try:
        f.all_authorized()
        f.prep({"bConfirm"})
        f.authorize("B", {"P28"})
        assert f.precheck("bSubmit") == "permission" and "bSubmit" not in f.ledger.valid()
        result["C44"] = {"approved_confirmation": f.report({"H25", "R"})["basic_confirm"]["status"],
                         "without_P28": f.precheck("bSubmit"), "generation_calls": 0}
        f.authorize("B", {"M", "Y"})
        f.prep({"bSubmit"})
        no_m_y = f.report({"H25", "R", "P28"})
        assert no_m_y["basic_prediction"]["status"] == "VERIFIED_OUTPUT"
        assert f.precheck("bTemplate") == f.precheck("bTruth") == "permission"
        f.authorize("B", {"Y"})
        f.prep({"bTemplate"})
        one = f.report({"H25", "R", "P28", "M"})
        assert one["basic_template"]["status"] == "VERIFIED_OUTPUT" and one["basic_truth"]["status"] == "GAP_REPORT"
        f.authorize("B", {"M"})
        f.prep({"bTruth"})
        other = f.report({"H25", "R", "P28", "Y"})
        assert other["basic_truth"]["status"] == "VERIFIED_OUTPUT" and other["basic_template"]["status"] == "GAP_REPORT"
        result["C45"] = {"without_both": [no_m_y[k]["status"] for k in
                                         ("basic_prediction","basic_template","basic_truth")],
                         "only_template": one["basic_template"]["status"],
                         "only_truth": other["basic_truth"]["status"]}
    finally:
        f.close()

    e = Fixture(root, "missing-independent-qualifications")
    try:
        e.all_authorized()
        e.authorize("A", {"encoder"})
        e.prep({"aCache", "aBase", "gReg"})
        assert e.reserve("H.42")["result"] == "prerequisite"
        no_encoder = e.report({"A0c", "activity", "generator"})
        e.authorize("A", {"eventSource"})
        e.prep({"aStation"})
        assert e.precheck("aEvent") == "permission"
        no_activity = e.report({"A0c", "encoder", "generator"})
        e.authorize("A", {"generatorQualified"})
        e.prep({"core9", "gPost"})
        no_generator = e.report({"A0c", "encoder", "activity"})
        assert no_generator["advanced_validation"]["status"] == "VERIFIED_OUTPUT"
        assert no_generator["text"]["status"] == "VERIFIED_OUTPUT"
        assert no_encoder["text"]["status"] == no_activity["text"]["status"] == "GAP_REPORT"
        assert no_generator["student_autonomy"]["status"] == "GAP_REPORT"
        result["C46"] = {"no_encoder_text": no_encoder["text"]["status"],
                         "no_activity_text": no_activity["text"]["status"],
                         "no_generator_advanced": no_generator["advanced_validation"]["status"],
                         "no_generator_autonomy": no_generator["student_autonomy"]["status"]}
        e.ledger.revoke("shared")
        e.authorize("A")
        # Scientific artifacts remain readable while no live resource receipt
        # can dispatch a further computational task.
        assert e.precheck("gDev") == "resources"
        state = e.ledger.snapshot()
        assert e.report({"A0c"})["advanced_validation"]["status"] == "VERIFIED_OUTPUT"
        assert e.ledger.snapshot() == state
        e.measure()
        assert e.run("gDev") == "committed"
        result["C47"] = {"without_any_available_resource": "resources",
                         "report_changes_to_book": 0, "same_book_after_new_measurement": True}
    finally:
        e.close()
    return result


def all_tiers(root):
    witnesses = {}
    for tier in EXPECTED_FITS:
        f = Fixture(root, "reachable-" + tier, tier=tier)
        try:
            if tier == "extended":
                f.all_authorized()
                f.authorize("A", {"encoder"})
                f.prep({"aCache", "aBase", "gReg"})
                assert f.reserve("H.42")["result"] == "prerequisite"
                first = f.ledger.snapshot()
                first_artifacts = {k: first["results"][k]["id"] for k in ("aCache", "aBase", "gReg")}
                f.reopen()
                assert f.precheck("H.42") == "permission"
                f.all_authorized()
                milestones = {}
                for gate, count in (("core9", 9), ("first12", 12), ("first17", 17), ("all33", 33)):
                    f.prep({gate})
                    milestones[gate] = f.fits()
                    assert milestones[gate] == count
                unchanged = {k: f.ledger.snapshot()["results"][k]["id"]
                             for k in first_artifacts}
                assert unchanged == first_artifacts
            else:
                f.all_authorized()
            f.prep({"reports"})
            actual = f.report(QUALIFIERS)
            assert "reports" in f.ledger.valid()
            assert f.fits() == EXPECTED_FITS[tier]
            assert all(actual[key]["status"] == "VERIFIED_OUTPUT" for key in OUTPUTS)
            partial = f.report(QUALIFIERS - {"Y"})
            assert partial["basic_template"]["status"] == "VERIFIED_OUTPUT"
            assert partial["full_evidence"]["status"] == "GAP_REPORT"
            witnesses[tier] = {"fits": f.fits(), "start_receipts":len(f.calls),
                               "via_report": actual["full_evidence"]["status"],
                               "without_Y": partial["full_evidence"]["status"]}
            if tier == "extended":
                assert f.calls.count("H.42") == f.calls.count("aScore") == 1
                end = f.ledger.snapshot()
                gdev = end["jobs"][end["results"]["gDev"]["id"]]
                completed_gdev = end["receipts"][gdev["settlement"]]["index"]
                frozen_a = end["receipts"][end["results"]["aLock"]["id"]]["index"]
                assert completed_gdev < frozen_a
                witnesses[tier].update(same_book_resumed=True, authorized_milestones=milestones,
                                       cold_H42=f.calls.count("H.42"), A7=f.calls.count("aScore"),
                                       gDev_before_aLock=True,
                                       retained_preparation=sorted(first_artifacts))
        finally:
            f.close()
    return {"C48": witnesses}


def structural():
    plan = CurrentPlan("extended")
    expected = plan.projection()
    mutations = {}
    def run(name, change, reject):
        template = deepcopy(expected)
        change(template)
        mutations[name] = denied_call(lambda: validate_graph(template), reject)
    def field(node, key, value):
        return lambda d: d["rows"][node].__setitem__(key, value)
    run("missing_exec_id", lambda d: d["rows"].pop("T.42"), "missing execution ID")
    run("route", lambda d: d.__setitem__("route", "numeric"), "must be full")
    run("direction", field("F0.inner.in.42", "output", "out"), "row identity")
    run("wrong_seed", field("H.17", "seed", 42), "row identity")
    run("missing_edge", field("H.42", "needs", ["K.42"]), "row identity")
    run("cycle", field("K.42", "needs", ["H.42"]), "row identity")
    run("unknown_field", field("H.42", "backdoor", True), "unknown or missing row field")
    run("phase_inversion", field("gLive", "phase", "R2"), "row identity")
    run("old_route_authority", lambda d: d["policy"]["H.42"]["permissions"].append("separateNumericScope"),
        "untrusted route projection")
    run("bool_as_integer", lambda d: d["policy"]["H.42"].__setitem__("one_shot", 1),
        "untrusted route projection")
    assert validate_graph(expected)
    assert plan.rows["aCache"]["phase"] == "R2" and "R1" not in plan.access_policy("aCache")["permissions"]
    forged = {"reports", "bTemplate", "bTruth", "aScore", "gLive"}
    mutation = denied_call(lambda: output_projection(plan, forged, QUALIFIERS), "not closed over prerequisites")
    combos = 0
    for outcome in product(("run", "skip", "exit"), repeat=5):
        delays = dict(zip(("Hpast", "Hrest", "L", "J", "wrong"), outcome, strict=True))
        for mix in ("run", "skip"):
            doc = CurrentPlan("extended", delays | {"mix": mix}).projection()
            assert validate_graph(doc)
            combos += 1
    return {"C51": mutations, "C52_current_policy": {"expanded_combinations":combos},
            "N151-005": mutation, "N151-006": mutations["bool_as_integer"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--structure-only", action="store_true")
    options = parser.parse_args()
    receipts = structural()
    if not options.structure_only:
        with TemporaryDirectory(prefix="route-fixture-") as work:
            root = Path(work)
            for test in (cold_and_resume, prerequisite_torture, order_lock_and_student,
                         missing_branches, all_tiers):
                receipts.update(test(root))
    print(json.dumps({"mode": "synthetic_only", "cases": receipts}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    if not __debug__:
        sys.exit("tests require assertions")
    main()
