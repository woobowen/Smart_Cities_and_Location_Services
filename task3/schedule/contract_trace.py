"""Validate offline contract references and describe field and output bindings.

These records document approved synthetic views. They do not authorize a
computation or grant direct access to data, artifacts or credentials.
"""

FAMILY_TASKS = {
    "B0": "bSource bGraph",
    "B1": "bBase",
    "B2": "bGap bConfirm gapcheck.confirm.in.42 gapcheck.confirm.out.42",
    "B3": "bTreeCal bTime bSpatial",
    "B4": "bTreeCal featureChoice bTune",
    "B5": "bGraphCal bGnn bExtra",
    "B6": "bLock bConfirm bSubmit bTemplate bTruth reports",
    "A0": "aCache",
    "A1": "aBase",
    "A2": "aCal aReady core9 first12",
    "A3": "core9 first12",
    "A4": "aStation aEvent aCal aHeldText",
    "A5": "core9 first17 all33",
    "A6": "aCost first17 all33",
    "A7": "aLock aHeldText aScore",
    "G1": "gReg H.42 gHVerify gSEVerify gPost gMatch",
    "G2": "gDev gReplay",
    "G3": "gLive",
}
BACKGROUND_REQUIREMENTS = frozenset(("X06", "X07"))


def validate_family_tasks(families, executable_ids):
    field = "执行节点见dependencies"
    if families.keys() != FAMILY_TASKS.keys():
        raise ValueError("trace/experiments.csv: experiment family IDs differ from the approved contract")
    for family, row in families.items():
        ids = row[field].split()
        expected = set(FAMILY_TASKS[family].split())
        unknown = set(ids) - executable_ids
        if unknown or len(set(ids)) != len(ids) or set(ids) != expected:
            raise ValueError(f"trace/experiments.csv {family} {field}: unknown IDs {sorted(unknown)}, "
                             f"unexpected IDs {sorted(set(ids) - expected)}, "
                             f"missing IDs {sorted(expected - set(ids))}, duplicates {len(ids) - len(set(ids))}")


def visibility_bindings(row_id, row, actor):
    """Exact approved views for graph, history prior and event-sensitive traces."""
    cfg = row.get("cfg")
    result = {}
    if row_id == "bGraph" or cfg == "F0+F4" or row_id == "bSpatial" or cfg in ("real", "identity", "wrong"):
        if row_id == "bGraph":
            fields = "versioned_road_adjacency"
        elif row_id == "bSpatial":
            fields = "checked_spatial_summary"
        elif cfg == "F0+F4":
            fields = "strictly_historical_neighbour_feature_projection"
        else:
            fields = {"real": "versioned_road_adjacency", "identity": "identity_comparison_adjacency",
                      "wrong": "checked_wrong_topology"}[cfg]
        result["V03"] = (actor, fields, "same_revision_before_forecast")
    if row_id == "aBase" or cfg in "H O C HBA HBB Hpast Hrest S E SE N I Q L U V W J".split():
        if row_id == "aBase":
            prior = "audited_full_and_reduced_reference_HA_tables"
        else:
            prior = {"HBA": "HA_from_full_source_with_reduced_supervision",
                     "HBB": "HA_from_reduced_source_with_reduced_supervision",
                     "Hpast": "HA_from_strictly_previous_training_days"}.get(cfg, "leave_out_training_day_and_frozen_HA_prior")
        result["V12"] = (actor, prior, "training_cutoff_2017_07_25")
    if row_id in ("aEvent", "aHeldText") or cfg in ("E", "SE", "U", "V", "W", "J"):
        timing = ("after_freeze_scoped_confirmation_batch" if row_id == "aHeldText"
                  else "train_validation_historical_review")
        fields = ("approved_event_fact_text" if row_id in ("aEvent", "aHeldText")
                  else "encoded_event_vector_and_approved_gate")
        result["V14"] = (actor, fields, timing)
    if cfg == "C":
        result["V09"] = (actor, "observed_weather_teaching_scenario", "C_hindcast_only")
    if row_id == "aScore":
        result["V18"] = (actor, "held_labels_one_frozen_confirmation", "only_after_aLock")
    if row_id == "bTune" or cfg in ("mix", "depth6", "eta03", "L1"):
        fields = "tuning_curves_and_feature_removal_summaries" if row_id == "bTune" else "approved_feature_view"
        result["V05"] = (actor, fields, "development_history_only")
    return {field_id: {"actor": value[0], "fields": value[1], "cutoff": value[2],
                       "phase": row["phase"], "stage": row.get("stage"), "scope": "trace_only"}
            for field_id, value in result.items()}


def gap_view(row_id):
    if row_id == "bGap":
        return {"day": 15, "purpose": "development", "permission": None}
    if row_id == "bConfirm" or row_id in ("gapcheck.confirm.in.42", "gapcheck.confirm.out.42"):
        permission = "scoringRole" if row_id == "bConfirm" else "isolatedBConfirmView"
        return {"day": 22, "purpose": "locked_confirmation", "permission": permission}
    return None

# Approved link identities from the course requirements and project boundary.
# Keep these independent of the editable requirement descriptions.
REQUIREMENT_LINKS = {
    "B01": "B0 B6", "B02": "B0 B6", "B03": "B3", "B04": "B3 B5", "B05": "B3",
    "B06": "B1 B3 B4 B6", "B07": "B5", "B08a": "B1 B3", "B08b": "B3 B5",
    "B08c": "B3 B4", "B09": "B6", "B10": "B0 B6",
    "A01": "A0", "A02": "A7", "A03": "A4 A5", "A04": "G1 G2", "A05": "G2",
    "A06": "G1 G2", "A07": "G2", "A08": "G2 G3", "A09": "G1", "A10": "A6 A7",
    "A11": "G3 A7", "A12": "A1 A2 G3",
    "P01": "B6 A7 G3", "P02": "B0 A0 G1", "P03": "B2 A3 G3", "P04": "B6 A7 G3",
    "X01": "B2 B5", "X02": "A3", "X03": "A2", "X04": "A5", "X05": "A5 A6",
    "X06": "A2", "X07": "B0 A0", "X08": "B1 B4 B5 A1 A2 A3 A5 A6 A7 G1 G2 G3",
    "Z01": "",
}
EVIDENCE_PRODUCTS = {
    "B0": "coverage与grid", "B1": "naive_daily", "B2": "gap_pairs", "B3": "features_delta",
    "B4": "curves与removals", "B5": "graph_pairs", "B6": "confirmation及prediction",
    "A0": "cache_gate与raw_alignment分开", "A1": "baselines", "A2": "context", "A3": "prior_pairs",
    "A4": "text_manifest", "A5": "factorial", "A6": "margins及cost", "A7": "paired_test",
    "G1": "input_trace", "G2": "replay_cases", "G3": "live_receipts",
}

# These cells select registered policies, not free-text interpretation.
# Other descriptive columns remain editable; the trace records these rules
# and has no authority to grant data or dispatch a job.
VIEW_RULES = {
    "V05": {
        "事件与可用截止": "strict_prior_day",
        "拟合与刷新": "prefix_only_exclude_gap_probes",
    },
    "V09": {
        "事件与可用截止": "observed_only_after_weather_event",
        "拟合与刷新": "C_only_train_weather_calendar_Hrest",
        "教学资格": "C_hindcast_only",
        "起报可用资格": "no_observed_future_weather",
    },
    "V14": {
        "事件与可用截止": "event_source_announced_before_origin",
        "拟合与刷新": "U_listed_all_V_gate_W_structured_J_same_facts",
        "缺失处理": "unlisted_zero_missing_source_blocked",
        "教学资格": "fixed_eval_E_SE_U_V_W_J",
        "起报可用资格": "strict_origin_blocked_without_period_evidence",
    },
    "V18": {
        "事件与可用截止": "held_labels_only_after_freeze",
        "拟合与刷新": "isolate_held_labels_from_training_and_selection",
        "教学资格": "one_frozen_confirmation",
        "起报可用资格": "never_planner_metrics",
    },
}


# Only these reviewed verbal forms describe B07. A new formulation must be
# reviewed independently before adding it to the controlled vocabulary.
DEEP_WORDING = frozenset({
    "GNN或Transformer", "图神经网络或Transformer", "图神经网络或者Transformer",
    "以图神经网络或Transformer实现课件深度模型实验",
    "在同一任务上检验图神经网络或Transformer",
    "采用图神经网络或者Transformer预测", "采用GNN或Transformer预测",
})
CHAPTER = {
    **dict.fromkeys("B0 B1 B2 B3 B4 B5 B6".split(), "../basic/BASIC.md"),
    **dict.fromkeys("A0 A1 A2 A3 A7".split(), "../advanced/ADVANCED.md"),
    **dict.fromkeys("A4 A5 A6".split(), "../advanced/TEXT.md"),
    **dict.fromkeys("G1 G2 G3".split(), "../agent/STUDENT.md"),
}
# In addition to policy IDs, the other cells that describe the same field
# govern its interpretation. A comment is never an override for a policy.
SOURCE_FIELDS = {
    "V05": {"字段与来源": "F1至F5滚动及画像", "教学资格": "可", "起报可用资格": "同V01",
            "缺失处理": "站向分判，B0冷站优先，小时同量纲"},
    "V09": {"字段与来源": "天气CSV与weather", "缺失处理": "不凭后验插值上实时"},
    "V14": {"字段与来源": "活动清单、邻近度及日向量"},
    "V18": {"字段与来源": "归一化、模型与测试目标", "缺失处理": "错版拒绝"},
}
FIELD_LINKS = {
    "V01": "B0 B3", "V02": "B6", "V03": "B0 B3 B5", "V04": "B0 B1",
    "V05": "B2 B3 B4", "V06": "B0", "V07": "A0 A2 A3", "V08": "A0 A2",
    "V09": "A2 A7", "V10": "A2 A7", "V11": "A0 A2", "V12": "A1 A2 A3 A5 A6",
    "V13": "A4 A5", "V14": "A4 A5 A6", "V15": "A4 G2", "V16": "A4",
    "V17": "G1 G2 G3", "V18": "A2 A7",
}


def visibility_origin(key):
    index = int(key[1:])
    owner = "B" if index <= 6 else "G" if index == 17 else "A"
    return {"题目": owner, "位置": CHAPTER["A4" if 13 <= index <= 16 else owner + ("1" if owner == "G" else "0")]}


def validate_visibility_families(links):
    if links.keys() != FIELD_LINKS.keys():
        raise ValueError("visibility family IDs differ from the approved contract")
    for key, expected in FIELD_LINKS.items():
        if type(links[key]) is not list or sorted(links[key]) != sorted(expected.split()):
            raise ValueError(f"visibility {key}: expected families {expected}")


def validate_contract_sources(requirements, families, visibility, executable_ids):
    """Validate editable sources before the compiler can derive any overlay."""
    validate_family_tasks(families, executable_ids)
    if requirements.keys() != REQUIREMENT_LINKS.keys():
        raise ValueError("trace/requirements.csv: requirement IDs differ from the approved contract")
    references = {}
    for key, row in requirements.items():
        declared = row["设计ID"].strip()
        links = [] if declared == "无" else declared.split()
        expected = REQUIREMENT_LINKS[key].split()
        if len(set(links)) != len(links) or set(links) != set(expected) or (not links and declared != "无"):
            raise ValueError(f"trace/requirements.csv {key} 设计ID: {links!r}; expected {expected!r}")
        authority = "不执行" if key in BACKGROUND_REQUIREMENTS else "边界验证" if key == "Z01" else "待"
        if row["实施验证"].strip() != authority:
            raise ValueError(f"trace/requirements.csv {key} 实施验证: expected {authority}")
        for field in ("来源定位", "未来交付位置"):
            if not row[field].strip():
                raise ValueError(f"trace/requirements.csv {key} {field}: empty")
        references[key] = expected
    deep = "".join(requirements["B07"].get("要求原意", "").split()).removesuffix("。")
    if deep not in DEEP_WORDING:
        raise ValueError("trace/requirements.csv B07 要求原意: deep prediction required")
    for key, expected in EVIDENCE_PRODUCTS.items():
        if families[key].get("设计定位") != CHAPTER[key]:
            raise ValueError(f"trace/experiments.csv {key} 设计定位: expected {CHAPTER[key]}")
        if families[key].get("评价合同") != "../CONTRACT.md":
            raise ValueError(f"trace/experiments.csv {key} 评价合同: wrong scoring contract")
        if families[key]["证据去向"].strip() != expected:
            raise ValueError(f"trace/experiments.csv {key} 证据去向: expected {expected}")
    if set(visibility) != {f"V{i:02}" for i in range(1, 19)}:
        raise ValueError("trace/visibility.csv: visibility ID set")
    for key in visibility:
        columns = visibility_origin(key) | VIEW_RULES.get(key, {}) | SOURCE_FIELDS.get(key, {})
        for column, token in columns.items():
            if visibility[key].get(column) != token:
                raise ValueError(f"trace/visibility.csv {key} {column}: expected policy {token}")
    return references
