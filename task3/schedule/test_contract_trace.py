"""Public redacted contract checks, without course data or private design files."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from contract_trace import FAMILY_TASKS, gap_view, validate_family_tasks, visibility_bindings
from routes import CurrentPlan, output_projection


def lineage(plan, key):
    return {key, *plan.ancestors(key)}


def report():
    graphs = {(tier, route): CurrentPlan(tier, b_route=route)
              for tier in ('floor', 'recommended', 'extended') for route in ('development', 'time', 'full')}
    keys = {key for plan in graphs.values() for key in plan.rows}
    fixture = {family: {'执行节点见dependencies': field} for family, field in FAMILY_TASKS.items()}
    validate_family_tasks(fixture, keys)
    for illicit_link in ('nonexistentB0Gate', 'bTemplate', 'aRaw', 'bSource'):
        wrong = deepcopy(fixture)
        wrong['B0']['执行节点见dependencies'] += ' ' + illicit_link
        try:
            validate_family_tasks(wrong, keys)
        except ValueError as error:
            assert 'B0' in str(error)
        else:
            raise AssertionError('accepted false execution reference: ' + illicit_link)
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
    assert len(day22) == 18 and set(visible) == {'V03','V05','V12','V14'}
    return {**direct, 'views': dict(visible), 'B2_day22': len(day22), 'route_projections': len(graphs),
            'family_source_mutations_rejected': 4, 'mode': 'static_synthetic'}


if __name__ == '__main__':
    print(json.dumps(report(), ensure_ascii=False, indent=2))
