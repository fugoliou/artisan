# FUGO: tests of the roast director (first crack marking, end-of-roast rule, schedule in step, start values)

import os
from types import SimpleNamespace
from typing import Any

import pytest

from artisanlib.fugo_roastplan import FINISH, IDLE, RUNNING, WAIT_TIME, RoastPlan, bean_key
from artisanlib.fugo_schedule import RoastDirector

CURVE = '/x/衣索比亞_冰山美梨_5kg.alog'


class FakeQmc:
    def __init__(self) -> None:
        self.flagstart = True
        self.timeindex = [0, 0, 0, 0, 0, 0, 0, 0]
        self.timex = [0.0]
        self.temp2 = [150.0]
        self.TPalarmtimeindex:Any = 3
        self.backgroundpath = CURVE
        self.fc_marks = 0
    def sample(self, t:float, bt:float) -> None:
        self.timex.append(t)
        self.temp2.append(bt)
    def mark1Cstart(self) -> None:
        self.fc_marks += 1
        self.timeindex[2] = len(self.timex) - 1
    @staticmethod
    def etypesf(n:int) -> str:
        return ['風量', '滾筒', '風門', '火力', '--'][n]

class FakeWindow:
    def __init__(self) -> None:
        self.qmc = FakeQmc()
        self.messages:list[str] = []
        self.eventslidermin = [0, 0, 0, 0]
        self.eventslidermax = [100, 100, 100, 100]
        self.calls:list[tuple[str, int, int]] = []
    def sendmessage(self, text:str, **_kw:Any) -> None:
        self.messages.append(text)
    def moveslider(self, n:int, v:int, **_kw:Any) -> None:
        self.calls.append(('move', n, v))
    def sliderReleased(self, n:int, **_kw:Any) -> None:
        self.calls.append(('release', n, 0))

@pytest.fixture
def director(tmp_path:Any) -> RoastDirector:
    plan = RoastPlan(os.path.join(str(tmp_path), 'plan.json'))
    d = RoastDirector.__new__(RoastDirector)   # without the Qt sound object
    d.aw = FakeWindow() # type: ignore[assignment]
    d.plan = plan
    d.sound = SimpleNamespace(start=lambda: None, stop=lambda: None) # type: ignore[assignment]
    d.state, d.left, d.silenced, d.preparing = IDLE, None, False, False
    d._roasting = d._fc_below = d._fc_auto_tried = d._finished = d._dropped = d._sounding = False # pylint: disable=protected-access
    d._fc_auto_idx, d._fc_seen, d._wait_ticks = -1, 0, 0 # pylint: disable=protected-access
    d._adopted = set() # pylint: disable=protected-access
    return d

def test_first_crack_is_marked_at_the_temperature_of_the_bean(director:RoastDirector) -> None:
    q:Any = director.aw.qmc
    key = bean_key(CURVE)
    director.plan.set_param(key, 'fc_temp', 198.0)
    director.tick()                                              # 150 degrees: well below
    q.sample(500, 197.5)
    director.tick()
    assert q.fc_marks == 0
    q.sample(505, 198.2)
    director.tick()
    assert q.fc_marks == 1 and director.plan.params(key)['fc_time'] == 505
    assert director.plan.params(key)['fc_temp'] == 198.0        # marked automatically: the set temperature is kept
    q.sample(510, 199.0)
    director.tick()
    assert q.fc_marks == 1

def test_not_while_cooling_down_after_the_charge_and_not_if_switched_off(director:RoastDirector) -> None:
    q:Any = director.aw.qmc
    key = bean_key(CURVE)
    director.plan.set_param(key, 'fc_temp', 140.0)
    q.sample(20, 145.0)                                          # charged hot: above the temperature, on the way down
    director.tick()
    assert q.fc_marks == 0
    q.sample(60, 90.0)
    director.tick()
    q.sample(100, 141.0)                                         # too early to be first crack
    director.tick()
    assert q.fc_marks == 0
    director.plan.set_param(key, 'fc_auto', False)
    q.sample(400, 141.0)
    director.tick()
    assert q.fc_marks == 0
    director.plan.set_param(key, 'fc_auto', True)
    director.tick()
    assert q.fc_marks == 1

def test_the_loaded_background_names_the_bean(director:RoastDirector) -> None:
    director.plan.add('/x/瓜地馬拉_花神_5kg.alog')
    director.plan.start_next()                                   # prepared, given up; then another curve loaded by hand
    assert director.current_key() == bean_key(CURVE)

def test_marking_first_crack_by_hand_corrects_the_bean(director:RoastDirector) -> None:
    q:Any = director.aw.qmc
    key = bean_key(CURVE)
    director.plan.set_param(key, 'fc_temp', 198.0)
    q.sample(480, 196.4)
    q.mark1Cstart()                                              # the operator heard it earlier
    director.tick()
    assert director.plan.params(key)['fc_temp'] == 196.4 and director.plan.params(key)['fc_time'] == 480
    q.sample(500, 198.5)
    director.tick()
    assert q.fc_marks == 1                                       # no second, automatic mark

def test_end_rule_runs_from_first_crack_and_stays_finished(director:RoastDirector) -> None:
    q:Any = director.aw.qmc
    key = bean_key(CURVE)
    for name, value in (('fc_temp', 198.0), ('end_temp', 204.0), ('dev_time', 90)):
        director.plan.set_param(key, name, value)
    director.tick()
    assert director.state == IDLE
    q.sample(500, 198.0)
    director.tick()
    q.sample(560, 202.0)
    director.tick()
    assert (director.state, director.left) == (RUNNING, 30)
    q.sample(580, 204.3)
    director.tick()
    assert (director.state, director.left) == (WAIT_TIME, 10)
    q.sample(590, 204.8)
    director.tick()
    assert director.state == FINISH and director.aw.messages[-1] == '到達結束條件：請下豆' # type: ignore[attr-defined]
    q.sample(592, 203.0)
    director.tick()
    assert director.state == FINISH                              # it stays, whatever the temperature does

def test_drop_finishes_the_scheduled_roast(director:RoastDirector) -> None:
    q:Any = director.aw.qmc
    director.plan.add(CURVE)
    director.plan.start_next()
    director.tick()
    q.timeindex[6] = 1
    director.tick()
    director.tick()
    assert director.plan.current() is None and director.plan.done_today() == 1 and director.state == IDLE

def test_start_values_go_to_the_sliders_named_alike(director:RoastDirector) -> None:
    key = bean_key(CURVE)
    director.plan.set_start(key, '火力', 60)
    director.plan.set_start(key, '滾筒', 155)                     # beyond the range of the slider
    assert director.send_start_values() == '滾筒 100、火力 60'
    assert director.aw.calls == [('move', 1, 100), ('release', 1, 0), ('move', 3, 60), ('release', 3, 0)] # type: ignore[attr-defined]

def test_a_roast_record_takes_the_parameters_of_its_background(director:RoastDirector, tmp_path:Any) -> None:
    from artisanlib.util import encodeLocalStrict, serialize
    director.plan.set_param(bean_key(CURVE), 'fc_temp', 198.0)
    record = os.path.join(str(tmp_path), '26-12-22_冰山美梨_#556.alog')
    serialize(record, {'backgroundpath': encodeLocalStrict(CURVE)})
    director.aw.qmc.backgroundpath = record # type: ignore[attr-defined]
    key = director.current_key()
    assert key == bean_key(record) != bean_key(CURVE)
    assert director.plan.params(key)['fc_temp'] == 198.0
    director.plan.set_param(key, 'fc_temp', 199.0)               # from here on its own
    assert director.plan.params(bean_key(CURVE))['fc_temp'] == 198.0

def test_a_saved_copy_takes_the_parameters_along(director:RoastDirector) -> None:
    plan = director.plan
    plan.set_param('a', 'end_temp', 204.0)
    assert plan.inherit('b', 'a') and plan.params('b')['end_temp'] == 204.0
    plan.set_param('a', 'end_temp', 205.0)
    assert not plan.inherit('b', 'a') and plan.params('b')['end_temp'] == 204.0   # never overwrites


def test_the_background_is_the_curve_asked_for_or_none(director:RoastDirector, tmp_path:Any) -> None:
    """The next roast must never be replayed over the curve of the roast before."""
    aw = director.aw
    qmc = aw.qmc
    wanted = tmp_path / 'next.alog'
    wanted.write_text('{}')
    cleared:list[bool] = []

    def delete_background() -> None:
        qmc.backgroundpath = ''
        qmc.backgroundprofile = None
        cleared.append(True)

    aw.deleteBackground = delete_background   # type: ignore[attr-defined]
    qmc.redraw = lambda *_a, **_k: None   # type: ignore[attr-defined]
    # Artisan loads it: that is the background
    def loads(path:str, _quiet:bool, _show:bool) -> None:
        qmc.backgroundpath = path
        qmc.backgroundprofile = {'timex': []}
    aw.loadbackgroundRedraw = loads   # type: ignore[attr-defined]
    assert director.load_background(str(wanted)) is True
    assert not cleared
    # Artisan refuses the file and leaves the one of the roast before: no background rather than the wrong one
    qmc.backgroundpath = '/roasts/before.alog'
    aw.loadbackgroundRedraw = lambda *_a: None   # type: ignore[attr-defined]
    assert director.load_background(str(wanted)) is False
    assert qmc.backgroundpath == '' and qmc.backgroundprofile is None
    # the file is gone
    qmc.backgroundpath = '/roasts/before.alog'
    qmc.backgroundprofile = {'timex': []}
    assert director.load_background(str(tmp_path / 'gone.alog')) is False
    assert qmc.backgroundpath == ''
