"""Independent micro-operator for the offline resource evidence fixtures."""
from itertools import groupby

from ledger import digest


def parts(origins, batch, *, limit=None):
    """Actual synthetic work chunks. Span triples are run-length encoding."""
    count = range(0, origins, batch)
    blocks = [(index, min(origins - index, batch)) for index in count[:limit]]
    spans = []
    for width, same_width in groupby(blocks, key=lambda item: item[1]):
        group = list(same_width)
        spans.append([group[0][0], width, len(group)])
    return spans


def work_receipt(job_id, job, epochs=1, *, best_round=None):
    basis = job['quote']['basis']
    kind = job['quote']['kind']
    cfg = job['key'].split('.')[0]
    if kind == 'A_fit':
        dates = 80 if cfg in {'HBA', 'HBB'} else 86
        entries = [(phase, epoch, None, origins, 8)
                   for epoch in range(1, epochs + 1)
                   for phase, origins in [('train', dates * 17), ('validation', 204)]]
    elif kind == 'validation_replay':
        entries = [('validation', 1, None, 204, job['grant']['physical_batch'])]
    elif job['key'] == 'aScore':
        entries = [('held', 1, arm, 425, 8) for arm in basis['arms']]
    elif kind in ('B_tree_fit', 'B_graph_fit'):
        entries = [('tree_fit' if kind == 'B_tree_fit' else 'graph_fit', 1, None, 1, 1)]
    else:
        return None
    result = {'job': job_id, 'quote': digest(job['quote']),
              'runs': [{'phase': phase, 'round': epoch, 'arm': arm, 'spans': parts(origins, batch)}
                       for phase, epoch, arm, origins, batch in entries]}
    if best_round is not None:
        result['best_round'] = best_round
    return result


def batch_count(trace):
    return sum(repeat for record in trace['runs'] for _, _, repeat in record['spans'])
