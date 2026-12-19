"""Public redacted contract checks, without course data or private design files."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from contract_trace import (
    BACKGROUND_REQUIREMENTS, EVIDENCE_PRODUCTS, FAMILY_TASKS, REQUIREMENT_LINKS, VIEW_RULES,
    gap_view, validate_contract_sources, visibility_bindings,
)
from routes import CurrentPlan, output_projection


def lineage(plan, key):
    return {key, *plan.ancestors(key)}



def redacted_source_cases(keys):
    """Exercise the same source validator as the private compiler."""
    requirements = {
        name: {"设计ID": links or "无", "来源定位": f"source-{name}", "未来交付位置": f"result-{name}",
               "实施验证": "不执行" if name in BACKGROUND_REQUIREMENTS else "边界验证" if name == "Z01" else "待"}
        for name, links in REQUIREMENT_LINKS.items()
    }
    families = {name: {"执行节点见dependencies": nodes, "证据去向": EVIDENCE_PRODUCTS[name]}
                for name, nodes in FAMILY_TASKS.items()}
    views = {f"V{i:02d}": dict(VIEW_RULES.get(f"V{i:02d}", {})) for i in range(1, 19)}
    base = requirements, families, views
    assert validate_contract_sources(*base, keys)['B07'] == ['B5']
    assert validate_contract_sources(*base, keys)['Z01'] == []
    edits = (
        ('illegal_gate', 1, 'B0', '执行节点见dependencies', 'bSource bGraph nonexistentB0Gate'),
        ('teacher_gnn_to_agent', 0, 'B07', '设计ID', 'G3'),
        ('teacher_gnn_to_tuning', 0, 'B07', '设计ID', 'B4'),
        ('teacher_gnn_omitted', 0, 'B07', '设计ID', '无'),
        ('teacher_gnn_duplicate', 0, 'B07', '设计ID', 'B5 B5'),
        ('b4_evidence_missing', 1, 'B4', '证据去向', ''),
        ('V09_weather', 2, 'V09', '起报可用资格', 'H/O/SE均可用未来实测天气'),
        ('V18_labels', 2, 'V18', '事件与可用截止', '训练时即可查测试标签'),
        ('V14_gate', 2, 'V14', '拟合与刷新', 'U按距离门，V有列项日全开'),
        ('V14_bad_retro', 2, 'V14', '起报可用资格', '可'),
        ('V05_cutoff', 2, 'V05', '事件与可用截止', 'F1至F5可读取目标日实况'),
        ('known_wrong_B0_route', 1, 'B0', '执行节点见dependencies', 'bSource bGraph bTemplate'),
        ('legacy_aRaw', 1, 'B0', '执行节点见dependencies', 'bSource bGraph aRaw'),
        ('duplicate_B0_node', 1, 'B0', '执行节点见dependencies', 'bSource bGraph bSource'),
        ('wrong_evidence_family', 1, 'B4', '证据去向', 'graph_pairs'),
        ('grant_background', 0, 'X07', '实施验证', '待'),
    )
    refusals = {}
    for name, table, key, column, value in edits:
        wrong = deepcopy(base)
        wrong[table][key][column] = value
        try:
            validate_contract_sources(*wrong, keys)
        except ValueError as error:
            assert key in str(error), (key, str(error))
            refusals[name] = str(error)
        else:
            raise AssertionError((name, "accepted unapproved edit"))
    positive = deepcopy(base)
    positive[0]["B04"]["设计ID"] = " B5   B3 "
    positive[0]["B07"]["description"] = "Equivalent wording is editable."
    assert validate_contract_sources(*positive, keys) == validate_contract_sources(*base, keys)
    return refusals

def report():
    graphs = {(tier, route): CurrentPlan(tier, b_route=route)
              for tier in ('floor', 'recommended', 'extended') for route in ('development', 'time', 'full')}
    keys = {key for plan in graphs.values() for key in plan.rows}
    refusals = redacted_source_cases(keys)
    direct = Counter()
    day22 = set()
    visible = Counter()
    for (tier, route), plan in graphs.items():
        verified = output_projection(plan, lineage(plan, 'bGap'), {'H25'})
        assert verified['basic_development']['status'] == 'VERIFIED_OUTPUT'
        assert verified['basic_tuning']['status'] == 'GAP_REPORT'
        for key, row in plan.rows.items():
            cfg = row.get('cfg')
            grants = visibility_bindings(key, row, plan.access_policy(key)['actor'])
            should_read_activity = cfg in {'E', 'SE', 'U', 'V', 'W', 'J'} or key in ('aEvent','aHeldText')
            assert ('V14' in grants) == should_read_activity, (tier, route, key)
            assert ('V09' in grants) == (cfg == 'C'), (tier, route, key)
            assert ('V18' in grants) == (key == 'aScore'), (tier, route, key)
            if 'V09' in grants:
                assert 'futureWeatherTeaching' in plan.access_policy(key)['permissions']
            if 'V18' in grants:
                assert plan.access_policy(key)['actor'] == 'scorer' and 'aLock' in lineage(plan, key)
            if cfg == 'F0+F4':
                assert route == 'full' and 'V03' in grants and 'bGraph' in lineage(plan, key)
            if cfg in ('K', 'T', 'G'):
                assert 'V12' not in grants
            for field in grants:
                visible[field] += 1
            gap = gap_view(key)
            if gap is not None and gap['day'] == 22:
                assert route != 'development' and gap['permission'] in plan.access_policy(key)['permissions']
                assert 'bLock' in lineage(plan, key)
                day22.add((tier, route, key))
            direct['rows'] += 1
            direct['edges'] += len(row['needs'])
        if 'bTune' in plan.rows:
            tuned = output_projection(plan, lineage(plan, 'bTune'), {'H25'})
            assert tuned['basic_tuning']['status'] == 'VERIFIED_OUTPUT'
            assert tuned['basic_confirm']['status'] == 'GAP_REPORT'
            submit = {'H25', 'P28'}
            b_prediction = output_projection(plan, lineage(plan, 'bSubmit'), submit)
            assert b_prediction['basic_prediction']['status'] == 'VERIFIED_OUTPUT'
            assert b_prediction['basic_template']['status'] == 'GAP_REPORT'
            assert b_prediction['basic_truth']['status'] == 'GAP_REPORT'
            for input_name, passed, withheld in (('M', 'basic_template', 'basic_truth'), ('Y', 'basic_truth', 'basic_template')):
                end = 'bTemplate' if input_name == 'M' else 'bTruth'
                report = output_projection(plan, lineage(plan, end), submit | {input_name})
                assert report[passed]['status'] == 'VERIFIED_OUTPUT'
                assert report[withheld]['status'] == 'GAP_REPORT'
    assert len(day22) == 18 and visible == {'V03': 80, 'V05': 86, 'V09': 9, 'V12': 249, 'V14': 99, 'V18': 9}
    return {**direct, 'views': dict(visible), 'B2_day22': len(day22), 'route_projections': len(graphs),
            'source_mutations_rejected': refusals, 'school_scenario_ids': ['Q33', 'Q36'], 'mode': 'static_synthetic'}


if __name__ == '__main__':
    print(json.dumps(report(), ensure_ascii=False, indent=2))
