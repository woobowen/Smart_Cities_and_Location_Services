"""Current R1.5.1 synthetic route and read-only delivery projection.

Plan remains the historical static reference. CurrentPlan is the only route
accepted by the current ledger. This module issues no execution authority.
"""
import json
from graphlib import TopologicalSorter

from plan import Plan, TIERS

B_ROUTES = ("development", "time", "full")
B_SCOPE = {
    "development": "BDevelopmentScope", "time": "separateTimeScope", "full": "fullB",
}
B_DECISIONS = frozenset(("mix", "wrong"))
A_DECISIONS = frozenset(("Hpast", "Hrest", "L", "J"))
ROLES = {
    "H.42": "student", "aHeldText": "custodian", "aScore": "scorer",
    "gHVerify": "verifier", "gSEVerify": "verifier", "gLive": "planner",
    "aLock": "coordinator", "bLock": "coordinator",
    "bConfirm": "scorer", "bTemplate": "verifier", "bTruth": "scorer", "reports": "reporter",
    "aCal": "calibrator", "bTreeCal": "calibrator", "bGraphCal": "calibrator",
    "aStation": "encoder", "aEvent": "encoder", "bSubmit": "forecaster",
}
PROCESSING_POOLS = {
    "aCost": "A", "aCache": "A", "aBase": "A", "aStation": "A", "aEvent": "A", "aCal": "A",
    "gHVerify": "A", "gSEVerify": "A", "gDev": "A", "aHeldText": "A",
    "aScore": "A", "gMatch": "A", "gReplay": "A", "gLive": "A",
    "bBase": "tree", "bTime": "tree", "bGap": "tree", "bTreeCal": "tree",
    "bGraphCal": "graph", "bSpatial": "graph", "bGnn": "graph", "bExtra": "graph",
    "bTune": "tree", "bTemplate": "tree", "reports": "shared", "bConfirm": "tree", "bSubmit": "tree", "bTruth": "tree",
}
ONCE = frozenset(("H.42", "aLock", "aHeldText", "aScore", "bLock", "bConfirm"))


def subject(key, row):
    if key == "reports":
        return "shared"
    if row.get("pool") in ("tree", "graph") or key.startswith("b") or key in (
        "featureChoice", "decision.wrong",
    ):
        return "B"
    return "A"


class CurrentPlan(Plan):
    """One full parent, with a B projection stored under the same identity."""

    def __init__(self, tier, outcomes=None, b_route="full", *, dynamic=False):
        if tier not in TIERS or b_route not in B_ROUTES:
            raise ValueError("unknown current tier or B projection; historic numeric excluded")
        if outcomes is not None and type(outcomes) is not dict:
            raise ValueError("outcomes must be an object")
        self.level = TIERS.index(tier)
        self.route = "full"
        self.b_route = b_route
        self.outcomes = {} if outcomes is None else dict(outcomes)
        if self.outcomes.keys() - (A_DECISIONS | B_DECISIONS):
            raise ValueError("unknown current branch decision")
        # Static projections show the maximum candidate set. An executing
        # ledger leaves conditional candidates absent pending a decision.
        pending = set()
        if b_route != "development":
            pending.add("mix")
        if tier == "extended":
            pending.update(A_DECISIONS)
            if b_route == "full":
                pending.add("wrong")
        effective = ({k: "skip" for k in pending} | self.outcomes if dynamic else self.outcomes)
        a_outcomes = {key: value for key, value in effective.items() if key in A_DECISIONS}
        b_outcomes = {key: value for key, value in effective.items() if key in B_DECISIONS}
        full = Plan(tier, "full", a_outcomes | (b_outcomes if b_route == "full" else {}))
        basic = full if b_route == "full" else Plan(tier, b_route, b_outcomes)
        self.rows = {key: row for key, row in full.rows.items() if subject(key, row) == "A"}
        self.rows.update((key, row) for key, row in basic.rows.items() if subject(key, row) == "B")
        self.tasks = dict(basic.tasks)
        # R1 is an immutable evidence generation. Any new source/role
        # materialization in the current parent has an R2 scope and lease.
        for row in self.rows.values():
            if row["phase"] == "R1":
                row["phase"] = "R2"
                row["permits"] = ["R2", *row["permits"][1:]]
        self.reviewed = full.reviewed & A_DECISIONS | basic.reviewed & B_DECISIONS

        # Check H and SE independently once each immutable parent exists.
        self.add("gHVerify", ["H.42"], "R2", "G1c")
        self.add("gSEVerify", ["SE.42"], "R2", "G1c")
        self.rows["gPost"]["needs"] = ["gHVerify", "gSEVerify"]
        # gReplay needs R2 gDev. Once A is locked the ledger closes R2
        # dispatch; require that independent prerequisite before freezing.
        self.rows["aLock"]["needs"].append("gDev")
        self.rows["gLive"]["permits"].extend(["generatorQualified", "hotOnly"])
        if "bConfirm" in self.rows:
            self.rows["bConfirm"]["permits"].append("scoringRole")
        for row in self.rows.values():
            if row.get("stage") == "confirm":
                row["permits"].append("isolatedBConfirmView")
        if b_route != "development":
            self.add("bTemplate", ["bSubmit"], "R5", "M templateRole")
            self.add("bTruth", ["bSubmit"], "R5", "Y scoringRole")
        if b_route == "full":
            self.add("reports", ["bTemplate", "bTruth", "gLive"], "R5",
                     "deliveryEvidence outsideRestore")
        self.graph = {key: row["needs"] for key, row in self.rows.items()}
        self.order = list(TopologicalSorter(self.graph).static_order())
        self.order.sort(key=lambda key: self.rows[key]["phase"])
        if self.rows.keys() != set(self.order):
            raise ValueError("unresolved current prerequisite")
        place = {key: index for index, key in enumerate(self.order)}
        if any(place[parent] >= place[key] for key, parents in self.graph.items() for parent in parents):
            raise ValueError("current phase inversion")

    def access_policy(self, key):
        row = self.rows[key]
        branch = subject(key, row)
        scope = {"A": "fullScope", "B": B_SCOPE[self.b_route], "shared": "completeScope"}[branch]
        pool = row.get("pool")
        permissions = [*row["permits"], scope]
        if pool:
            permissions.append("currentCalibration." + pool)
        permissions = list(dict.fromkeys(permissions))
        resource_pool = pool or PROCESSING_POOLS.get(key)
        return {
            "branch": branch, "actor": ("coordinator" if key.startswith("decision.")
                                        else ROLES.get(key, "batch")),
            "permissions": permissions, "one_shot": key in ONCE,
            "requires_calibration": pool is not None, "resource_pool": resource_pool,
            "computes": resource_pool is not None,
        }

    def projection(self):
        return {
            "route": self.route, "b_route": self.b_route, "tier": TIERS[self.level],
            "outcomes": self.outcomes.copy(), "reviewed": sorted(self.reviewed),
            "rows": self.rows, "order": self.order, "tasks": self.tasks,
            "policy": {key: self.access_policy(key) for key in self.rows},
            "budget": self.budget(),
        }


def validate_graph(document):
    """Reject unapproved IDs, row identity drift and changed edges or permissions."""
    if type(document) is not dict or document.get("route") != "full":
        raise ValueError("current parent route must be full")
    try:
        expected = CurrentPlan(document["tier"], document["outcomes"], document["b_route"]).projection()
    except KeyError as exc:
        raise ValueError("missing route identity") from exc
    if document.keys() != expected.keys() or type(document["rows"]) is not dict:
        raise ValueError("unknown or absent projection fields")
    if document["rows"].keys() != expected["rows"].keys():
        raise ValueError("unknown or missing execution ID")
    for key, row in document["rows"].items():
        known = expected["rows"][key]
        if type(row) is not dict or row.keys() != known.keys():
            raise ValueError(f"unknown or missing row field: {key}")
        if any(type(row[field]) is not type(value) or row[field] != value
               for field, value in known.items()):
            raise ValueError(f"row identity, ordering edge or phase changed: {key}")
    for field, value in expected.items():
        if json.dumps(document[field], sort_keys=True) != json.dumps(value, sort_keys=True):
            raise ValueError(f"untrusted route projection: {field}")
    return True


# (artifact parents, independently-qualified inputs, available deliverable,
#  false claim to withhold). A projection reports evidence even after compute
# expires. It neither accepts score contents nor modifies any ledger.
OUTPUTS = {
    "basic_intake": (("bSource",), ("H25",), "2019 历史输入核查", "原题已做完"),
    "basic_development": (("bTime", "bGap"), ("H25",), "可行的时间开发和缺件记录", "图增量、封存确认"),
    "basic_tuning": (("bTune",), ("H25",), "调参开发结果及实际组合决定与证据", "封存确认"),
    "basic_spatial": (("bSpatial", "bGnn"), ("H25", "R"), "路网与空间配对分析", "无路网的图结论"),
    "basic_confirm": (("bConfirm",), ("H25",), "已冻结的 19–25 日确认结果", "29 日真值或模板认证"),
    "basic_prediction": (("bSubmit",), ("H25", "P28"), "冻结 29 日预测", "模板已认证、29 日已计分"),
    "basic_template": (("bSubmit", "bTemplate"), ("H25", "P28", "M"), "官方模板认证", "29 日真值已计分"),
    "basic_truth": (("bSubmit", "bTruth"), ("H25", "P28", "Y"), "合法真值的冻结计分", "官方模板认证"),
    "advanced_intake": (("aCache",), ("A0c",), "缓存核源与获准的合规准备", "本轮新数值结果"),
    "advanced_validation": (("core9",), ("A0c",), "已核验证结果及分层反例", "25 日确认、完整扩大档"),
    "advanced_frozen": (("aScore",), ("A0c",), "统一一次冻结确认及回退结论", "再次确认或反向改参"),
    "text": (("S.42", "E.42", "SE.42", "N.42"), ("encoder", "activity"),
             "已核的文本增量和负例，按实际阶段界定", "未核向量、未获支持的协同"),
    "student_registration": (("gReg",), (), "G1a 空登记与接口检查", "G1b 冷启动已通过"),
    "student_component": (("gPost",), (), "已核 H/SE 冷启及组件", "G3 自主规划通过"),
    "student_replay": (("gReplay",), (), "锁后学生回放及工具回执", "G3 自主规划通过"),
    "student_autonomy": (("gLive",), ("generator",), "受控热查询自主评测", "新的拟合、冷启或额度"),
    "full_evidence": (("reports", "bTemplate", "bTruth", "aScore", "gLive"),
                      ("H25", "R", "P28", "M", "Y", "A0c", "encoder", "activity",
                       "generator", "outsideRestore"),
                      "全量技术证据齐备，交独立验收", "用户验收、Evidence Lock 或已经提交"),
}
QUALIFIERS = frozenset(input_id for _, inputs, _, _ in OUTPUTS.values() for input_id in inputs)


def output_projection(plan, valid, qualified):
    if not isinstance(plan, CurrentPlan):
        raise ValueError("projection requires the current full parent")
    valid = frozenset(valid)
    qualified = frozenset(qualified)
    if valid - plan.rows.keys() or qualified - QUALIFIERS:
        raise ValueError("unknown projection evidence")
    if any(not set(plan.graph[key]) <= valid for key in valid):
        raise ValueError("projection evidence is not closed over prerequisites")
    rows = {}
    for key, (parents, inputs, deliverable, prohibited) in OUTPUTS.items():
        missing_artifacts = sorted(set(parents) - valid)
        missing_inputs = sorted(set(inputs) - qualified)
        ready = not (missing_artifacts or missing_inputs)
        rows[key] = {
            "status": "VERIFIED_OUTPUT" if ready else "GAP_REPORT",
            "parents": list(parents), "inputs": list(inputs),
            "present_artifacts": sorted(set(parents) & valid),
            "missing_artifacts": missing_artifacts, "missing_inputs": missing_inputs,
            "deliverable": deliverable if ready else "仅交已具证据、适用范围及缺件说明",
            "when_complete": deliverable, "cannot_claim": prohibited,
            "conditions_to_resume": [*missing_inputs, *missing_artifacts],
        }
    rows["reproducibility"] = {"status": "INDEX_ONLY", "deliverable": "版本与现有证据索引",
                               "cannot_claim": "整项通过或提交"}
    return rows


def row_profiles(plan):
    """Typed rows with distinct fit, task, decision, seal and delivery identities."""
    def kind(key, row):
        if "pool" in row:
            return "fit"
        if key.startswith("decision."):
            return "decision"
        if key in ("aLock", "bLock"):
            return "freeze"
        if key in ("reports", "bTemplate", "bTruth"):
            return "delivery"
        return "task"
    return {
        key: {"kind": kind(key, row), "route": plan.route, "b_route": plan.b_route,
              "branch": subject(key, row), "phase": row["phase"],
              "config": row.get("cfg"), "seed": row.get("seed"),
              "direction": row.get("output"), "pool": row.get("pool"),
              "family": row.get("family"), "stage": row.get("stage"),
              "needs": list(row["needs"]), "permissions": plan.access_policy(key)["permissions"]}
        for key, row in plan.rows.items()
    }


def tier_plans():
    """Default run-outcome snapshots for each B projection, no live permissions."""
    return {tier: {b: CurrentPlan(tier, b_route=b).projection() for b in B_ROUTES}
            for tier in TIERS}
