"""Permanent synthetic regressions for durable admission and callback identity."""
from pathlib import Path
from contextlib import closing
from tempfile import TemporaryDirectory
import json

from ledger import LedgerError, digest
from test_lifecycle import D, LARGE, Rig
from test_routes import Fixture, fp


def check(root):
    timer = {}
    def fault(point, op):
        if point == "before_replace" and op == timer.get("op"):
            fixture.clock = timer["deadline"]
    fixture = Fixture(root,"lifecycle-final",fault=fault)
    f=fixture
    try:
        f.all_authorized()
        entry=f.reserve("aCache")["job"]
        starts=[]
        def seen(receipt):
            starts.append(receipt["job"])
        lead="start-one"
        allowed,_=f.ledger.dispatch(lead,entry,seen)
        assert allowed["result"]=="dispatch_once"
        proof={"evidence":b"ok"}
        assert f.ledger.finish("settle-one",entry,proof,lambda a,b:True)["result"]=="committed"
        next_job=f.reserve("aBase")["job"]
        other="d."+digest(lead)[:40]
        assert f.ledger.dispatch(other,next_job,seen)[0]["result"]=="dispatch_once"
        assert f.ledger.dispatch(lead,entry,seen)[0]["result"]=="already_dispatched"
        assert starts==[entry,next_job]
        f.ledger.fail("stop-two",next_job,fp("terminal"),terminal=True)
        incident=f.ledger.invalidate("corruption","aCache","damaged",fp("evidence"))["incident"]
        expiry=f.clock+4
        f.ledger.authorize("A",{"backupRead"},expiry,fp("backup lease"))
        timer.update(op="restore-late",deadline=expiry)
        before=f.ledger.snapshot()
        receipt=f.ledger.restore("restore-late","aCache",entry,proof,incident=incident)
        assert receipt["result"]=="backup_permission" and f.ledger.snapshot()["incidents"]==before["incidents"]
        assert "aCache" not in f.ledger.valid()
        f.ledger.authorize("A",{"backupRead"},expiry+50,fp("renew backup"))
        assert f.ledger.restore("restore-renewed","aCache",entry,proof,incident=incident)["result"]=="restored"
        return {"late_restore":receipt["result"],"actual_callbacks":len(starts),"control_alias_same_business":True}
    finally:
        f.close()


def conflict(root):
    with closing(Fixture(root,"lifecycle-meter")) as f:
        f.all_authorized()
        state=f.ledger.snapshot()
        old=next(iter(state["samples"].values()))
        try:
            f.ledger.measure("@lease.invalid",fp("other"),{"seconds":0},f.clock+200)
        except LedgerError as error:
            assert str(error)=="invalid_operation"
        else:
            raise AssertionError("reserved ID accepted as an external operation")
        assert f.precheck("aCache")=="allowed"
        day=f.clock
        same=old["sample"]
        receipt=f.ledger.measure("inconsistent-proof",same,{"seconds":0},day+200,measured_at=day)
        assert receipt["result"]=="measurement_conflict" and f.precheck("aCache")=="resources"
        assert f.measure()["result"]=="measured" and f.precheck("aCache")=="allowed"
        return {"same_proof_status":receipt["result"], "successor":f.precheck("aCache")}


def delayed_measurement(root):
    rig=Rig(root,tier='floor')
    try:
        job=rig.reserve('aCache')['job']
        assert rig.b.dispatch(rig.op('begin'),job,lambda _:None)[0]['result']=='dispatch_once'
        op=rig.op('finish-crossing')
        at=rig.clock.value+1
        commit_time=at+1
        def advance(stage,name):
            if stage=='before_replace' and name==op:
                rig.clock.value=commit_time
        rig.b._fault=advance
        assert rig.b.finish(op,job,{'evidence':b'ok'},lambda *_:True)['result']=='committed'
        rig.clock.tick()
        meter=rig.op('delayed')
        read=rig.measure_at(meter,D(meter),LARGE|{'disk_bytes':48},at+1000,at=at)
        result=rig.reserve('aBase')['result']
        finished=rig.b.snapshot()['jobs'][job]['finished_at']
        assert finished==commit_time and read['baseline']['disk_bytes']==0
        assert result=='current_disk_bytes'
        return {'sampled':at,'finished':finished,'successor':result}
    finally:
        rig.close()


def continually_advancing_clock(root):
    f=Fixture(root,'unstable-clock')
    try:
        f.all_authorized()
        path=f.ledger.path.read_bytes()
        steps=[]
        def advance(stage,op):
            if stage=='before_replace':
                f.clock+=1
                steps.append(op)
        f.ledger._fault=advance
        try:
            f.reserve('aCache')
        except LedgerError as error:
            assert str(error)=='unstable_commit_clock',error
        else:
            raise AssertionError('unstable clock still wrote a reservation')
        assert len(steps)==4 and f.ledger.path.read_bytes()==path
        f.ledger._fault=lambda stage,op:None
        assert f.reserve('aCache')['result']=='reserved'
        return {'attempts':len(steps),'durable_before_recovery':False,'new_op_works':True}
    finally:
        f.close()


if __name__=="__main__":
    with TemporaryDirectory(prefix="effective-commit-") as folder:
        root=Path(folder)
        print(json.dumps({"synthetic":True,"commit":check(root),"meter":conflict(root),
            "crossing":delayed_measurement(root),"unstable_clock":continually_advancing_clock(root)}))
