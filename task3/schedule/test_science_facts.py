"""Offline synthetic regression of science facts and execution grants."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from plan import TRIGGERS
from test_routes import Fixture, FIT_BYTES, fp
from test_workload import work_receipt
from test_spatial_support import statement


def yes(cfg):
    return "eligiblePair" if cfg == "mix" else TRIGGERS[cfg] + "." + cfg


def no(cfg):
    return "noPair" if cfg == "mix" else "notTriggered." + cfg


def decide(f, cfg, outcome):
    return f.ledger.decide(f.next("decide"), cfg, outcome, fp(cfg + "." + outcome),
                           **statement(f.ledger,cfg,outcome))


def expect(result, wanted):
    assert result["result"] == wanted, (result, wanted)
    return result


def freeze_request(f, branch):
    manifest = {k:fp("independent freeze "+k)
                for k in ("params","mask","scorer","thresholds","fallback")}
    manifest.update(f.ledger.manifest_fields(branch))
    return f.ledger.freeze(f.next("freeze"), branch, manifest)


def inspect(f):
    state = f.ledger.snapshot()
    keys = ("events","results","jobs","science_facts","decisions","decision_history","locks")
    return {k:state[k] for k in keys} | {"valid":sorted(f.ledger.valid()), "callbacks":f.calls.copy()}


def mix(root):
    f = Fixture(root, "mix-science", b_route="time")
    try:
        f.all_authorized()
        f.prep({"bTime"})
        f.authorize("B", science={yes("mix"), no("mix")})
        expect(decide(f,"mix","run"), "conflicting_decision_evidence")
        f.decide("mix","run")
        key = "mix.inner.in.42"
        old = f.ledger.snapshot()["science_facts"]["mix"]
        f.authorize("B")
        assert f.precheck(key) == "allowed" and f.ledger.snapshot()["science_facts"]["mix"] == old
        f.authorize("B", science={yes("mix")})
        assert f.precheck(key) == "allowed"
        reserved = expect(f.reserve(key),"reserved")["job"]
        f.authorize("B", science={yes("mix"), no("mix")})
        reply, _ = f.ledger.dispatch(f.next("start"), reserved, lambda r:f.calls.append(r["job"]))
        assert reply["result"] != "dispatch_once" and reserved not in f.calls
        f.reopen()
        f.all_authorized()
        assert f.precheck(key) == "decision_required"
        f.authorize("B", science={yes("mix")})
        job = expect(f.reserve(key),"reserved")["job"]
        reply, _ = f.ledger.dispatch(f.next("start"),job,lambda r:f.calls.append(r["job"]))
        expect(reply,"dispatch_once")
        before = f.ledger.snapshot()["jobs"][job]
        f.authorize("B", science={no("mix")})
        result = f.ledger.finish(f.next("finish"),job,FIT_BYTES,lambda a,b:True,
                                 work=work_receipt(job,before))
        assert result["state"] == "quarantined" and key not in f.ledger.valid()
        assert f.ledger.snapshot()["jobs"][job]["settled_cost"] == before["cost"]
        assert f.calls.count(job) == 1
        f.authorize("B", science={yes("mix")})
        assert f.precheck(key) == "already_claimed"
        return inspect(f)
    finally:
        f.close()


def skipped_and_locked(root):
    f = Fixture(root, "skip-science", b_route="time")
    try:
        f.all_authorized()
        f.prep({"bTime"})
        f.decide("mix", "skip")
        for facts in ({yes("mix"), no("mix")}, {yes("mix")}):
            f.authorize("B", science=facts)
            assert f.precheck("featureChoice") == "decision_required"
        f.authorize("B", science={no("mix")})
        f.prep({"bLock"})
        lock = deepcopy(f.ledger.snapshot()["locks"]["B"])
        assert "bLock" in f.ledger.valid()
        f.authorize("B", science={yes("mix")})
        assert "bLock" not in f.ledger.valid() and "featureChoice" not in f.ledger.valid()
        assert f.ledger.snapshot()["locks"]["B"] == lock and f.precheck("gReg") == "allowed"
        expect(freeze_request(f,"B"),"scientific_lock")
        f.reopen()
        assert "bLock" not in f.ledger.valid() and f.ledger.snapshot()["locks"]["B"] == lock
        assert not any(k.startswith("mix.") for k in f.calls)
        return inspect(f)
    finally:
        f.close()


def extension(root):
    f = Fixture(root, "extension-science", tier="extended")
    configs = ("Hpast","Hrest","L","J")
    try:
        f.all_authorized()
        f.prep({"all33"})
        for cfg in configs:
            f.decide(cfg,"run")
        keys = [k for k in f.plan.order if f.plan.rows[k].get("cfg") in configs]
        assert len(keys) == 12 and all(f.precheck(k)=="allowed" for k in keys)
        f.authorize("A", science={no(c) for c in configs})
        rejected = {k:f.reserve(k)["result"] for k in keys}
        assert set(rejected.values()) == {"prerequisite"}
        expect(freeze_request(f,"A"),"prerequisite")
        f.reopen()
        f.all_authorized()
        assert all(f.precheck(k)=="prerequisite" for k in keys)
        assert not any(k in f.calls for k in keys) and f.fits()==33
        f.authorize("A", science={yes(c) for c in configs})
        for k in keys:
            assert f.run(k)=="committed"
        f.prep({"aLock","gReplay"})
        assert f.fits()==45 and all(k in f.ledger.valid() for k in keys)
        expect(freeze_request(f,"A"),"scientific_lock")
        snapshot = f.ledger.snapshot()
        lock = deepcopy(snapshot["locks"]["A"])
        run = snapshot["results"]["H.42"]["id"]
        reader = f.ledger.hot_reader(role="planner",manifest=lock["manifest_sha256"])
        expect(reader("H.42",run),"same_run")
        f.authorize("A",science={no("J")})
        expect(reader("H.42",run),"no_valid_match")
        assert f.ledger.snapshot()["locks"]["A"]==lock
        assert f.precheck("bSource")=="allowed" and f.calls.count("aScore")==1
        return inspect(f) | {"rejected":rejected,"clarified_commits":len(keys),"a_locked_once":True}
    finally:
        f.close()


def wrong_and_scope(root):
    f = Fixture(root,"wrong-science",tier="extended")
    try:
        f.all_authorized()
        f.prep({"bGnn"})
        f.decide("wrong","run")
        key = "wrong.inner.joint.42"
        readings = {}
        for tag,facts in (("omitted",set()),("same",{yes("wrong")}),("opposite",{no("wrong")}),
                          ("conflicting",{yes("wrong"),no("wrong")})):
            f.authorize("B",science=facts)
            readings[tag] = f.precheck(key)
        assert readings == dict(omitted="allowed",same="allowed",
                                opposite="prerequisite",conflicting="prerequisite")
        f.authorize("B",science={yes("wrong")})
        assert f.run(key)=="committed"
        return inspect(f) | {"fact_cases":readings}
    finally:
        f.close()


def expires_and_route(root):
    f = Fixture(root,"route-science",b_route="time")
    try:
        f.all_authorized()
        f.prep({"bTime"})
        f.authorize("B",science={yes("mix")},science_expires=f.clock+2)
        expect(decide(f,"mix","run"),"decided")
        f.authorize("B")
        assert f.precheck("mix.inner.in.42")=="allowed"
        f.clock += 2
        assert f.precheck("mix.inner.in.42")=="decision_required"
        expect(f.ledger.replan(f.next("to-dev"),b_route="development"),"replanned")
        f.authorize("B")
        expect(f.ledger.replan(f.next("back"),b_route="time"),"replanned")
        f.authorize("B")
        assert f.precheck("featureChoice")=="decision_required"
        f.decide("mix","exit")
        assert f.run("featureChoice")=="committed"
        assert not any(k.startswith("mix.") for k in f.calls)
        return inspect(f)
    finally:
        f.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw",type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="science-facts-") as temporary:
        root = Path(temporary)
        evidence = {case.__name__:case(root) for case in
                    (mix,skipped_and_locked,extension,wrong_and_scope,expires_and_route)}
    if args.raw:
        args.raw.write_text(json.dumps(evidence,sort_keys=True))
    print(json.dumps({"mode":"synthetic","cases":{k:{"calls":len(v["callbacks"]),
                        "events":len(v["events"])} for k,v in evidence.items()}}))


if __name__ == "__main__":
    main()
