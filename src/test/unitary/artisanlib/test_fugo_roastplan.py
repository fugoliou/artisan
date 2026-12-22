# FUGO: tests of the roast schedule, the parameters per bean and the end-of-roast rule

import os
from typing import Any

import pytest

from artisanlib.fugo_roastplan import (FINISH, IDLE, RUNNING, WAIT_TEMP, WAIT_TIME, RoastPlan, bean_key, bean_subtitle, bean_title,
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

def test_bean_identity() -> None:
    a = bean_key('/x/衣索比亞_冰山美梨_5kg.alog')
    assert a == bean_key('C:/y/衣索比亞_冰山美梨_5kg_#556.alog') != bean_key('/x/衣索比亞_冰山美梨_3kg.alog')
    assert bean_key('/x/冰山_#556.alog') == bean_key('/x/冰山.alog')
    assert bean_title('/x/衣索比亞_冰山美梨_5kg_#556.alog') == '冰山美梨'
    assert bean_subtitle('/x/衣索比亞_冰山美梨_5kg_#556.alog') == '衣索比亞・5kg・#556 版'
    assert bean_subtitle('/x/衣索比亞_冰山美梨_5kg.alog') == '衣索比亞・5kg・原版'
    assert bean_title('/x/冰山_#556.alog') == '冰山' and bean_subtitle('/x/冰山.alog') == ''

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
