# FUGO: tests of the playback takeover / set point editing logic (requirements 2 and 3)

import os
from types import SimpleNamespace
from typing import Any

import pytest

from artisanlib.util import deserialize, serialize
from artisanlib.fugo_playback import PlaybackController, format_time, move_event_index


class FakeSignal:
    def __init__(self) -> None:
        self.count = 0
    def emit(self) -> None:
        self.count += 1

class FakeQmc:
    def __init__(self) -> None:
        self.timeB = [float(i) for i in range(0, 600)]         # 1s sampling
        self.timeindexB = [10, 0, 0, 0, 0, 0, 500, 0]             # CHARGE at 10s, DROP at 500s
        self.backgroundEvents = [100, 100, 200, 300, 400]
        self.backgroundEtypes = [0, 3, 3, 3, 0]
        self.backgroundEvalues = [8.0, 10.0, 8.0, 6.0, 9.0]       # internal values (external = (v-1)*10)
        self.backgroundEStrings = ['', '', '', '', '']
        self.backgroundprofile:Any = {'x': 1}
        self.backgroundpath = ''
        self.backgroundPlaybackEvents = True
        self.replayedBackgroundEvents:set[int] = set()
        self.specialeventplayback = [True, False, False, True]
        self.replayType = 0
        self.flagstart = False
        self.timeindex = [-1, 0, 0, 0, 0, 0, 0, 0]
        self.roastbatchnr = 0
        self.roastbatchprefix = '#'
        self.clock = 0.0
        self.timeclock = SimpleNamespace(elapsedMilli=lambda: self.clock)
        self.redraws = 0
    def turn_playback_event_ON(self) -> None:
        if not self.backgroundPlaybackEvents:
            self.replayedBackgroundEvents = {i for i, e in enumerate(self.backgroundEvents) if self.timeB[e] <= self.clock}
            self.backgroundPlaybackEvents = True
    def turn_playback_event_OFF(self) -> None:
        self.backgroundPlaybackEvents = False
        self.replayedBackgroundEvents = set()
    @staticmethod
    def eventsInternal2ExternalValue(v:float) -> int:
        return round((v - 1) * 10)
    @staticmethod
    def eventsExternal2InternalValue(v:int) -> float:
        return v / 10 + 1
    def redraw_keep_view(self, **_kw:Any) -> None:
        self.redraws += 1

class FakeWindow:
    def __init__(self) -> None:
        self.qmc = FakeQmc()
        self.updatePlaybackIndicatorSignal = FakeSignal()
        self.eventslidermin = [0, 0, 0, 0]
        self.eventslidermax = [100, 100, 100, 100]
        self.messages:list[str] = []
        self.slider_calls:list[tuple[str, int, int]] = []
    def sendmessage(self, msg:str, **_kw:Any) -> None:
        self.messages.append(msg)
    def moveslider(self, n:int, v:int, forceLCDupdate:bool = False) -> None: # noqa: ARG002
        self.slider_calls.append(('move', n, v))
    def sliderReleased(self, n:int, force:bool = False) -> None: # noqa: ARG002
        self.slider_calls.append(('release', n, 0))


@pytest.fixture
def ctl() -> PlaybackController:
    c = PlaybackController(FakeWindow()) # type: ignore[arg-type]
    c.sync_background()
    return c

def start_roast(c:PlaybackController, now:float) -> None:
    qmc:Any = c.aw.qmc
    qmc.flagstart = True
    qmc.timeindex[0] = 10
    qmc.clock = now


def test_format_time() -> None:
    assert format_time(0) == '00:00'
    assert format_time(125) == '02:05'
    assert format_time(-5) == '-00:05'

def test_move_event_index() -> None:
    times = [float(i) * 2 for i in range(100)] # 2s sampling
    assert move_event_index(times, 10, 5, 0, 99) in {12, 13}
    assert move_event_index(times, 10, -5, 0, 99) in {7, 8}
    assert move_event_index(times, 10, 0.5, 0, 99) == 11   # moves at least one sample
    assert move_event_index(times, 10, 50, 0, 15) == 15    # clamped
    assert move_event_index(times, 10, -50, 8, 99) == 8

def test_manual_takeover_and_resume(ctl:PlaybackController) -> None:
    qmc:Any = ctl.aw.qmc
    start_roast(ctl, 150)
    assert ctl.is_playing()
    ctl.toggle()
    assert not qmc.backgroundPlaybackEvents
    ctl.toggle()
    assert qmc.backgroundPlaybackEvents
    # events in the past are marked as done, so playback continues with the next pending one
    assert qmc.replayedBackgroundEvents == {0, 1}

def test_slider_move_takes_over_only_while_roasting(ctl:PlaybackController) -> None:
    qmc:Any = ctl.aw.qmc
    ctl.user_moved_slider()
    assert qmc.backgroundPlaybackEvents     # not roasting: nothing happens
    start_roast(ctl, 150)
    ctl.set_slider(3, 250)
    assert not qmc.backgroundPlaybackEvents
    aw:Any = ctl.aw
    assert aw.slider_calls == [('move', 3, 100), ('release', 3, 0)] # clamped to slider max and sent through Artisan

def test_executed_and_event_rows(ctl:PlaybackController) -> None:
    assert ctl.event_rows() == [0, 1, 2, 3, 4]
    assert not ctl.executed(0)   # nothing is executed before the roast
    start_roast(ctl, 250)
    assert [ctl.executed(i) for i in range(5)] == [True, True, True, False, False]
    assert ctl.event_time(2) == 190
    assert ctl.event_value(2) == 70

def test_edit_value(ctl:PlaybackController) -> None:
    qmc:Any = ctl.aw.qmc
    start_roast(ctl, 250)
    ctl.set_event_value(0, 30)      # executed: ignored
    assert qmc.backgroundEvalues[0] == 8.0
    ctl.set_event_value(3, 45)
    assert ctl.event_value(3) == 45
    ctl.set_event_value(3, 999)
    assert ctl.event_value(3) == 100
    assert ctl.modified(3) and not ctl.modified(2)
    assert ctl.any_modified()

def test_move_event_limits(ctl:PlaybackController) -> None:
    qmc:Any = ctl.aw.qmc
    start_roast(ctl, 250)
    ctl.move_event(3, 30)
    assert qmc.backgroundEvents[3] == 330
    ctl.move_event(3, -1000)         # not into the past
    assert qmc.backgroundEvents[3] >= 251
    ctl.move_event(3, 1000)          # not after DROP
    assert qmc.backgroundEvents[3] == 500
    ctl.move_event(2, 60)            # executed: ignored
    assert qmc.backgroundEvents[2] == 200

def test_move_event_cannot_pass_same_type_neighbour(ctl:PlaybackController) -> None:
    qmc:Any = ctl.aw.qmc
    ctl.move_event(2, 500)
    assert qmc.backgroundEvents[2] == 299
    ctl.move_event(2, -500)
    assert qmc.backgroundEvents[2] == 101
    ctl.restore_all()
    assert qmc.backgroundEvents == [100, 100, 200, 300, 400]

def test_save_modified_background_after_drop(ctl:PlaybackController, tmp_path:Any) -> None:
    qmc:Any = ctl.aw.qmc
    original = os.path.join(str(tmp_path), '瓜地馬拉-綜合.alog')
    profile = {'title': 'x', 'roastUUID': 'abc', 'specialevents': [100, 100, 200, 300, 400], 'specialeventstype': [0, 3, 3, 3, 0],
        'specialeventsvalue': [8.0, 10.0, 8.0, 6.0, 9.0], 'specialeventsStrings': ['', '', '', '', '']}
    serialize(original, profile)
    before = open(original, 'rb').read()
    qmc.backgroundpath = original
    ctl.sync_background()

    ctl.watch_roast_end()
    start_roast(ctl, 250)
    ctl.watch_roast_end()
    ctl.enter_manual()
    ctl.set_event_value(3, 45)
    ctl.move_event(4, 20)
    # DROP, then OFF
    qmc.timeindex[6] = 480
    qmc.roastbatchnr = 546
    qmc.flagstart = False
    ctl.watch_roast_end()

    saved = os.path.join(str(tmp_path), '瓜地馬拉-綜合_#546.alog')
    assert os.path.isfile(saved)
    assert open(original, 'rb').read() == before           # original untouched
    new = deserialize(saved)
    assert new['specialevents'] == [100, 100, 200, 300, 420]
    assert new['specialeventsvalue'][3] == 5.5
    assert new['roastUUID'] != 'abc'
    assert new['title'] == 'x'
    # loaded background is back to the original and playback is on again for the next roast
    assert qmc.backgroundEvents == [100, 100, 200, 300, 400]
    assert qmc.backgroundEvalues[3] == 6.0
    assert qmc.backgroundPlaybackEvents
    # a second roast with the same batch number does not overwrite
    assert ctl.modified_background_path() == os.path.join(str(tmp_path), '瓜地馬拉-綜合_#546_2.alog')

def test_no_copy_without_drop_or_changes(ctl:PlaybackController, tmp_path:Any) -> None:
    qmc:Any = ctl.aw.qmc
    original = os.path.join(str(tmp_path), 'a.alog')
    serialize(original, {'specialevents': [], 'specialeventstype': [], 'specialeventsvalue': [], 'specialeventsStrings': []})
    qmc.backgroundpath = original
    ctl.sync_background()
    start_roast(ctl, 250)
    ctl.watch_roast_end()
    ctl.set_event_value(3, 45)
    qmc.flagstart = False            # OFF without DROP: aborted roast
    ctl.watch_roast_end()
    assert os.listdir(str(tmp_path)) == ['a.alog']
