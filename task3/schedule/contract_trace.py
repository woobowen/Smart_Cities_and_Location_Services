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
