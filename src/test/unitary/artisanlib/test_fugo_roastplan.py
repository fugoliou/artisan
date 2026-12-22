# FUGO: tests of the roast schedule, the parameters per bean and the end-of-roast rule

import os
from typing import Any

import pytest

from artisanlib.fugo_roastplan import (FINISH, IDLE, RUNNING, WAIT_TEMP, WAIT_TIME, RoastPlan, bean_key, legacy_key, bean_subtitle, bean_title,
    end_decision)

P:dict[str, Any] = {'end_temp': 204.0, 'dev_time': 90, 'tolerance': 1.0, 'compensation': 15}


def test_end_rule_both_targets() -> None:
    assert end_decision(200.0, None, P) == (IDLE, None)              # no first crack yet
    assert end_decision(200.0, 60, P) == (RUNNING, 30)
    assert end_decision(204.0, 90, P) == (FINISH, None)

def test_end_rule_temperature_first() -> None:
    assert end_decision(204.2, 80, P) == (WAIT_TIME, 10)             # within 1 degree: wait for the time
    assert end_decision(205.0, 85, P) == (WAIT_TIME, 5)
    assert end_decision(204.8, 90, P) == (FINISH, None)              # the time is reached within the tolerance
    assert end_decision(205.1, 85, P) == (FINISH, None)              # ran over the tolerance: end now
    assert end_decision(206.0, 80, dict(P, tolerance=2.5)) == (WAIT_TIME, 10)   # the tolerance is a parameter

def test_end_rule_time_first() -> None:
    assert end_decision(203.0, 90, P) == (WAIT_TEMP, 15)             # wait for the temperature, 15 s at most
    assert end_decision(203.5, 100, P) == (WAIT_TEMP, 5)
    assert end_decision(204.0, 100, P) == (FINISH, None)             # the temperature arrived
    assert end_decision(203.5, 105, P) == (FINISH, None)             # the compensation time is used up
    assert end_decision(203.5, 105, dict(P, compensation=20)) == (WAIT_TEMP, 5)

def test_end_rule_single_targets() -> None:
    assert end_decision(203.0, 200, {'end_temp': 204.0, 'dev_time': None}) == (RUNNING, None)
    assert end_decision(204.0, None, {'end_temp': 204.0, 'dev_time': None}) == (FINISH, None)
    assert end_decision(190.0, 90, {'end_temp': None, 'dev_time': 90}) == (FINISH, None)
    assert end_decision(190.0, 50, {'end_temp': None, 'dev_time': 90}) == (RUNNING, 40)
    assert end_decision(210.0, 100, {}) == (IDLE, None)

def test_key_is_the_file_name() -> None:
    a = bean_key('/x/衣索比亞_冰山美梨_5kg.alog')
    assert a == bean_key('C:/y/衣索比亞_冰山美梨_5KG.alog') != bean_key('/x/衣索比亞_冰山美梨_5kg_#556.alog')
    assert legacy_key('/x/冰山_#556.alog') == legacy_key('/x/冰山.alog')

def test_parameters_travel_inside_the_file(tmp_path:Any) -> None:
    from artisanlib.util import deserialize, serialize
    import shutil
    curve = os.path.join(str(tmp_path), '衣索比亞_冰山美梨_5kg.alog')
    serialize(curve, {'timex': [0.0, 1.0], 'title': 'x'})
    plan = RoastPlan(os.path.join(str(tmp_path), 'plan.json'))
    plan.attach(curve)
    assert 'fugo_params' not in deserialize(curve)               # nothing set: the file is left alone
    plan.set_param(bean_key(curve), 'fc_temp', 198.0)
    plan.set_start(bean_key(curve), '火力', 60)
    stored = deserialize(curve)
    assert stored['fugo_params'] == {'fc_temp': 198.0, 'start': {'火力': 60}} and stored['timex'] == [0.0, 1.0]
    # renamed and opened on a computer that never saw it
    renamed = os.path.join(str(tmp_path), '新名字.alog')
    shutil.copy(curve, renamed)
    other = RoastPlan(os.path.join(str(tmp_path), 'other.json'))
    other.attach(renamed)
    assert other.params(bean_key(renamed))['fc_temp'] == 198.0 and other.params(bean_key(renamed))['start'] == {'火力': 60}

def test_a_file_that_lost_its_parameters_gets_them_back_from_the_store(tmp_path:Any) -> None:
    from artisanlib.util import deserialize, serialize
    curve = os.path.join(str(tmp_path), '冰山_#556.alog')
    serialize(curve, {'title': 'x'})
    plan = RoastPlan(os.path.join(str(tmp_path), 'plan.json'))
    plan.set_param(legacy_key(curve), 'end_temp', 204.0)         # stored by an earlier version, under the shared key
    plan.attach(curve)
    assert plan.params(bean_key(curve))['end_temp'] == 204.0 and deserialize(curve)['fugo_params'] == {'end_temp': 204.0}
    serialize(curve, {'title': 'saved again by plain Artisan'})
    again = RoastPlan(os.path.join(str(tmp_path), 'plan.json'))
    again.attach(curve)
    assert deserialize(curve)['fugo_params'] == {'end_temp': 204.0}


@pytest.fixture
def plan(tmp_path:Any) -> RoastPlan:
    return RoastPlan(os.path.join(str(tmp_path), 'plan.json'))

def test_parameters_per_bean(plan:RoastPlan) -> None:
    key = bean_key('/x/衣索比亞_冰山美梨_5kg.alog')
    assert plan.params(key)['tolerance'] == 1.0 and plan.params(key)['fc_temp'] is None
    plan.set_start(key, '火力', 60)
    plan.set_start(key, '滾筒', 55)
    plan.set_param(key, 'fc_temp', 198.0)
    again = RoastPlan(plan.path)
    assert again.params(key)['start'] == {'火力': 60, '滾筒': 55} and again.params(key)['fc_temp'] == 198.0
    assert again.params('another bean')['start'] == {}          # every bean has parameters of its own
    again.set_start(key, '滾筒', None)
    assert again.params(key)['start'] == {'火力': 60}

def test_schedule(plan:RoastPlan) -> None:
    a = plan.add('/x/a.alog')
    b = plan.add('/x/b.alog')
    c = plan.add('/x/c.alog')
    plan.move(c['id'], -1)
    assert [i['path'] for i in plan.queue()] == ['/x/a.alog', '/x/c.alog', '/x/b.alog']
    plan.duplicate(a['id'])                                      # the same bean once more, right after
    assert [i['path'] for i in plan.queue()] == ['/x/a.alog', '/x/a.alog', '/x/c.alog', '/x/b.alog']
    plan.remove(b['id'])
    assert plan.start_next()['id'] == a['id'] and plan.current()['path'] == '/x/a.alog' # type: ignore[index]
    plan.duplicate()                                             # during a roast: the same again as the next one
    assert [i['path'] for i in plan.queue()] == ['/x/a.alog', '/x/a.alog', '/x/c.alog']
    plan.finish_current('2026-12-22')
    assert plan.current() is None and plan.done_today('2026-12-22') == 1 and plan.done_today('2026-12-23') == 0
    again = RoastPlan(plan.path)
    assert len(again.queue()) == 3 and again.done_today('2026-12-22') == 1
    for _ in range(4):
        again.start_next()
    assert again.queue() == [] and again.start_next() is None


def test_same_bean_in_a_row_is_one_group(tmp_path:Any) -> None:
    """Roasts of the same curve that follow each other are shown as one card with their number."""
    from artisanlib.fugo_roastplan import RoastPlan
    plan = RoastPlan(str(tmp_path / 'plan.json'))
    a1 = plan.add('a.alog')['id']
    a2 = plan.add('a.alog')['id']
    b1 = plan.add('b.alog')['id']
    a3 = plan.add('a.alog')['id']
    assert [(g['path'], len(g['ids'])) for g in plan.groups()] == [('a.alog', 2), ('b.alog', 1), ('a.alog', 1)]
    plan.move_group(b1, -1)   # the single roast goes before the two
    assert [i['id'] for i in plan.queue()] == [b1, a1, a2, a3]
    assert [(g['path'], len(g['ids'])) for g in plan.groups()] == [('b.alog', 1), ('a.alog', 3)]   # now three in a row
    plan.duplicate(a3)        # one more of that bean
    assert len(plan.groups()[1]['ids']) == 4
    plan.remove(plan.groups()[1]['ids'][-1])   # one less
    assert len(plan.groups()[1]['ids']) == 3
    plan.remove_group(a1)
    assert [i['id'] for i in plan.queue()] == [b1]


def test_group_dragged_to_another_place(tmp_path:Any) -> None:
    """A card of the schedule dropped elsewhere takes all its roasts along."""
    plan = RoastPlan(str(tmp_path / 'plan.json'))
    a1 = plan.add('a.alog')['id']
    a2 = plan.add('a.alog')['id']
    b1 = plan.add('b.alog')['id']
    c1 = plan.add('c.alog')['id']
    plan.move_group_to(a1, None)          # to the end
    assert [i['id'] for i in plan.queue()] == [b1, c1, a1, a2]
    plan.move_group_to(a2, 1)             # in front of c
    assert [i['id'] for i in plan.queue()] == [b1, a1, a2, c1]
    plan.move_group_to(c1, 0)             # to the front
    assert [i['id'] for i in plan.queue()] == [c1, b1, a1, a2]
    plan.move_group_to(b1, 1)             # onto its own place: nothing changes
    assert [i['id'] for i in plan.queue()] == [c1, b1, a1, a2]
