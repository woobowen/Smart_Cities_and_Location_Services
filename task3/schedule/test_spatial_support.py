"""Tiny synthetic independent-adjudicator input for ledger drivers."""
import b4


def score(value, day=0):
    daily = [value] * 7
    daily[day] -= 1
    return dict(daily=daily, guards=[sum(daily)/7]*2 + [value+1, value+1, value, value])


def statement(book, key, outcome=None, *, winners=('F1', 'F2'), mix=4, tuning=12):
    if key not in ('mix', 'featureChoice', 'bTune'):
        return {}
    state = book.snapshot()
    if key == 'mix':
        if outcome == 'skip':
            winners = winners[:1]
        rows = {'F0':score(10)}
        for name in b4.SINGLES:
            if name == 'F0+F4' and state['b_route'] != 'full':
                continue
            group = name.split('+')[1]
            index = winners.index(group) if group in winners else 4
            rows[name] = score(7+index, 1+index)
    elif key == 'featureChoice':
        rows = {'mix':score(mix)} if state['outcomes']['mix']=='run' else {}
    else:
        rows = {k:score(tuning) for k in (b4.TUNES[:1] if state['tier']=='floor' else b4.TUNES)}
    return {'selection':b4.selection(state, key, rows, b4.digest('synthetic-m2-mask'), outcome=outcome)}
