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
    CHAPTER, FIELD_LINKS, SOURCE_FIELDS, visibility_origin, validate_visibility_families,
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
    requirements["B07"]["要求原意"] = "图神经网络或 Transformer"
    families = {name: {"执行节点见dependencies": nodes, "证据去向": EVIDENCE_PRODUCTS[name],
                       "设计定位": CHAPTER[name], "评价合同": "../CONTRACT.md"}
                for name, nodes in FAMILY_TASKS.items()}
    views = {key: visibility_origin(key) | VIEW_RULES.get(key, {}) | SOURCE_FIELDS.get(key, {})
             for key in FIELD_LINKS}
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
        ('B5_wrong_chapter', 1, 'B5', '设计定位', '../agent/STUDENT.md'),
        ('B4_wrong_goal', 1, 'B4', '评价合同', '../basic/BASIC.md'),
        ('B07_disclaim', 0, 'B07', '要求原意', 'GNN 或 Transformer 仅供阅读，无需完成'),
        ('V09_wrong_branch', 2, 'V09', '题目', 'B'),
        ('V18_wrong_branch', 2, 'V18', '题目', 'B'),
        ('V05_leak', 2, 'V05', '起报可用资格', '使用预测日已知部分可估计缺槽'),
        ('V09_impute', 2, 'V09', '缺失处理', '无预报时 H 退用训练时对齐的未来实况'),
        ('V14_wrong_source', 2, 'V14', '字段与来源', '含事后客流的活动向量'),
        ('V14_wrong_doc', 2, 'V14', '位置', '../basic/BASIC.md'),
        ('V18_retry', 2, 'V18', '缺失处理', '可按测试分数重选'),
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
    families_by_view = {key: names.split() for key, names in FIELD_LINKS.items()}
    assert families_by_view['V09'] == families_by_view['V18'] == ['A2', 'A7']
    validate_visibility_families(families_by_view)
    for key, wrong in (("V09", ["B5", "A7"]), ("V18", ["A2", "G3"]), ("V05", ["B3", "B3", "B4"])):
        try:
            validate_visibility_families(families_by_view | {key: wrong})
        except ValueError as error:
            assert key in str(error)
            refusals[key + "_wrong_family"] = str(error)
        else:
            raise AssertionError((key, wrong))
    positive = deepcopy(base)
    positive[0]["B07"]["要求原意"] = "在同一任务上检验图神经网络或 Transformer。"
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
