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
        self.specialevents:list[int] = []
        self.specialeventstype:list[int] = []
        self.specialeventsStrings:list[str] = []
        self.timex:list[float] = []
        self.beepedBackgroundEvents:set[int] = set()
        self.Betypes = ['風量', '滾筒', '風門', '火力', '--']
        self.specialeventplayback = [True, False, False, True]
        self.replayType = 0
        # background BT: drops from 200 to 100 at the turning point (60s), then rises 0.25 C/s
        self.temp2B = [200 - (100/60)*t if t <= 60 else 100 + (t - 60)*0.25 for t in range(600)]
        self.stemp2B = list(self.temp2B)
        self.temp1B = list(self.temp2B)
        self.stemp1B = list(self.temp2B)
        self.ctemp1:list[float] = []
        self.ctemp2:list[float] = []
        self.TPalarmtimeindex:Any = None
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
    def etypesf(n:int) -> str:
        return ['風量', '滾筒', '風門', '火力', '--'][n]
    def Betypesf(self, n:int) -> str:
        return self.Betypes[n]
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
        self.eventslidervalues = [0, 0, 0, 0]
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
    c.fill_all = False   # the tests below work on the bare events; filling is tested on its own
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
    # the table stays as edited while the roast is on screen; once it is cleared the loaded background is back
    # to the original, and playback is on again for the next roast
    assert qmc.backgroundEvents == [100, 100, 200, 300, 420]
    qmc.timeindex[0] = -1
    ctl.watch_roast_end()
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


def test_groups_and_event_temp(ctl:PlaybackController) -> None:
    assert ctl.groups() == [[0, 1], [2], [3], [4]]     # the two events at the same sample form one set point
    assert ctl.background_tp() == 60
    assert ctl.event_temp(2) == 135.0                 # 100 + (200-60)*0.25

def test_move_by_temperature(ctl:PlaybackController) -> None:
    qmc:Any = ctl.aw.qmc
    qmc.replayType = 1
    ctl.move_group([2], 5, by_temp=True)              # +5 C at 0.25 C/s = 20 samples later
    assert qmc.backgroundEvents[2] == 220
    ctl.move_group([2], -10, by_temp=True)
    assert qmc.backgroundEvents[2] == 180
    ctl.move_group([0, 1], 2, by_temp=True)           # a set point of two events moves as one
    assert qmc.backgroundEvents[0] == qmc.backgroundEvents[1] == 108

def test_resume_by_temperature_keeps_events_not_yet_reached(ctl:PlaybackController) -> None:
    qmc:Any = ctl.aw.qmc
    qmc.replayType = 1
    start_roast(ctl, 320)            # by time the events at 100, 200 and 300 are in the past
    qmc.TPalarmtimeindex = 70
    qmc.ctemp2 = [140.0]             # but the roast runs behind: BT 140 is where the background was at 220s
    assert ctl.temp_phase()
    ctl.enter_manual()
    assert [ctl.executed(i) for i in range(5)] == [True, True, True, False, False]
    ctl.resume_playback()
    assert qmc.replayedBackgroundEvents == {0, 1, 2}   # event 3 (160 C) stays pending although its time has passed
    # a pending set point cannot be moved below the temperature the roast is at
    ctl.move_group([3], -100, by_temp=True)
    assert qmc.stemp2B[qmc.backgroundEvents[3]] > 140.0


def test_drum_events_are_not_listed(ctl:PlaybackController) -> None:
    qmc:Any = ctl.aw.qmc
    qmc.specialeventplayback = [True, True, False, True]
    qmc.backgroundEtypes = [0, 1, 3, 3, 0]
    assert ctl.event_rows() == [0, 2, 3, 4]


def test_resume_sets_fire_and_air_back_to_the_curve(ctl:PlaybackController) -> None:
    aw:Any = ctl.aw
    start_roast(ctl, 250)            # curve at 250s: air 70 (event at 100s), fire 70 (event at 200s)
    ctl.enter_manual()
    aw.eventslidervalues = [70, 0, 0, 20]   # the operator lowered the fire by hand; air is still on the curve
    aw.slider_calls.clear()
    ctl.resume_playback()
    assert aw.slider_calls == [('move', 3, 70), ('release', 3, 0)]   # only the fire needs to go back
    assert '火力 70' in aw.messages[-1]

def test_resume_before_the_roast_changes_nothing(ctl:PlaybackController) -> None:
    aw:Any = ctl.aw
    aw.qmc.backgroundPlaybackEvents = False
    ctl.resume_playback()
    assert aw.slider_calls == []

def test_version_of_a_version_is_named_after_the_bean(ctl:PlaybackController, tmp_path:Any) -> None:
    aw:Any = ctl.aw
    for name, expected in (('衣索比亞_冰山美梨_5kg_#540.alog', '衣索比亞_冰山美梨_5kg_#556.alog'),
            ('衣索比亞_冰山美梨_5kg.alog', '衣索比亞_冰山美梨_5kg_#556.alog'), ('冰山_#540.alog', '冰山_#556.alog')):
        path = os.path.join(str(tmp_path), name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write('{}')
        aw.qmc.backgroundpath = path
        aw.qmc.roastbatchprefix = '#'
        aw.qmc.roastbatchnr = 556
        assert os.path.basename(str(ctl.modified_background_path())) == expected


# -- every type editable at every set point --------------------------------------------------------

def test_a_type_missing_at_a_set_point_can_be_set_there(ctl:PlaybackController) -> None:
    q:Any = ctl.aw.qmc
    ctl.sync_background()
    assert ctl.editable_types() == [0, 3]
    assert ctl.carried_value(200, 0) == 70          # air is still at 70 (set at 100s) when the fire changes at 200s
    i = ctl.ensure_event(200, 0)                    # the set point at 200s gets an air value of its own
    assert (q.backgroundEvents, q.backgroundEtypes) == ([100, 100, 200, 200, 300, 400], [0, 3, 3, 0, 3, 0])
    assert i == 3 and ctl.event_value(i) == 70 and ctl.modified(i) and not ctl.modified(4)
    assert ctl.ensure_event(200, 0) == 3            # already there: nothing added
    ctl.set_event_value(i, 55)
    assert ctl.groups() == [[0, 1], [2, 3], [4], [5]]
    assert not ctl.sync_background()                # still the same background: the originals are kept
    ctl.restore_all()
    assert q.backgroundEvents == [100, 100, 200, 300, 400] and q.backgroundEtypes == [0, 3, 3, 3, 0]
    assert not ctl.any_modified()

def test_adding_an_event_keeps_the_replayed_ones(ctl:PlaybackController) -> None:
    q:Any = ctl.aw.qmc
    start_roast(ctl, 250)
    ctl.sync_background()
    q.replayedBackgroundEvents = {0, 1, 2}
    ctl.ensure_event(300, 0)
    assert q.backgroundEvents == [100, 100, 200, 300, 300, 400] and q.replayedBackgroundEvents == {0, 1, 2}
    ctl.ensure_event(150, 3)                        # (not offered by the panel for a point already passed)
    assert q.replayedBackgroundEvents == {0, 1, 3}

# -- hold --------------------------------------------------------------------------------------------

def test_hold_keeps_the_values_for_its_time_whatever_the_temperature(ctl:PlaybackController) -> None:
    aw:Any = ctl.aw
    q = aw.qmc
    q.replayType = 1
    ctl.sync_background()
    group = ctl.set_hold([2], 120)                  # the set point at 200s (135 C) holds for 2:00
    assert ctl.hold_seconds(group) == 120 and len(group) == 2      # it got an air value of its own too
    assert q.backgroundEStrings[group[0]] == 'hold=120' and ctl.any_modified()
    start_roast(ctl, 190)
    q.TPalarmtimeindex = 5
    q.ctemp2 = [134.0]
    q.replayedBackgroundEvents = {0, 1}
    ctl.watch_hold()
    assert not ctl.holding()                        # not there yet
    q.ctemp2 = [135.5]
    q.replayedBackgroundEvents = {0, 1, 2, 3}       # Artisan fired the set point
    ctl.watch_hold()
    assert ctl.holding() and not q.backgroundPlaybackEvents and round(ctl.hold_left()) == 120
    q.clock = 250
    q.ctemp2 = [165.0]                              # the roast ran past the set point at 300s (160 C) meanwhile
    ctl.watch_hold()
    assert ctl.holding() and aw.slider_calls == []  # nothing is sent during the hold
    q.clock = 311
    aw.eventslidervalues = [70, 0, 0, 70]
    ctl.watch_hold()
    assert not ctl.holding() and q.backgroundPlaybackEvents
    assert ('move', 3, 50) in aw.slider_calls       # time is up: the next set point (300s) is executed
    assert q.replayedBackgroundEvents == {0, 1, 2, 3, 4}             # the one at 400s is still to come
    assert aw.messages[-1].startswith('定時結束')
    ctl.watch_hold()
    assert not ctl.holding()                        # a hold runs only once

def test_takeover_ends_a_hold(ctl:PlaybackController) -> None:
    q:Any = ctl.aw.qmc
    ctl.sync_background()
    ctl.set_hold([2], 60)
    start_roast(ctl, 205)
    q.replayedBackgroundEvents = {0, 1, 2, 3}
    ctl.watch_hold()
    assert ctl.holding()
    ctl.toggle()
    assert not ctl.holding() and not q.backgroundPlaybackEvents      # manual now
    q.clock = 400
    ctl.watch_hold()
    assert not q.backgroundPlaybackEvents                            # and it stays manual
    ctl.toggle()
    assert q.backgroundPlaybackEvents

def test_hold_can_be_removed_again(ctl:PlaybackController) -> None:
    q:Any = ctl.aw.qmc
    ctl.sync_background()
    group = ctl.set_hold([4], 30)
    group = ctl.set_hold(group, 0)
    assert ctl.hold_seconds(group) == 0 and all('hold' not in x for x in q.backgroundEStrings)

def test_names_differing_between_background_and_setup(ctl:PlaybackController) -> None:
    q:Any = ctl.aw.qmc
    q.Betypes[3] = '火電'
    assert ctl.mismatched_types() == [3]
    ctl.align_names()
    assert ctl.mismatched_types() == [] and q.Betypesf(3) == '火力'

def test_after_a_hold_the_next_set_point_runs_even_below_its_temperature(ctl:PlaybackController) -> None:
    aw:Any = ctl.aw
    q = aw.qmc
    q.replayType = 1
    ctl.sync_background()
    ctl.set_hold([2], 60)
    start_roast(ctl, 200)
    q.TPalarmtimeindex = 5
    q.ctemp2 = [135.5]
    q.replayedBackgroundEvents = {0, 1, 2, 3}
    ctl.watch_hold()
    q.clock = 261
    q.ctemp2 = [140.0]                              # far below the 160 C of the next set point
    aw.eventslidervalues = [70, 0, 0, 70]
    ctl.watch_hold()
    assert not ctl.holding() and ('move', 3, 50) in aw.slider_calls and q.replayedBackgroundEvents == {0, 1, 2, 3, 4}

def test_a_hold_on_the_last_set_point_just_ends(ctl:PlaybackController) -> None:
    q:Any = ctl.aw.qmc
    ctl.sync_background()
    group = ctl.set_hold([4], 30)
    start_roast(ctl, 401)
    q.replayedBackgroundEvents = set(range(len(q.backgroundEvents)))
    ctl.watch_hold()
    assert ctl.holding()
    q.clock = 432
    ctl.watch_hold()
    assert not ctl.holding() and q.backgroundPlaybackEvents and ctl.aw.slider_calls == [] and group

def test_old_name_of_the_fire_is_unified_on_load(ctl:PlaybackController) -> None:
    q:Any = ctl.aw.qmc
    q.Betypes[3] = '火電'
    q.Betypes[0] = '進風'                 # an unknown difference is left for the operator to decide
    q.backgroundprofile = {'another': 1}  # as if this background just got loaded
    ctl.sync_background()
    assert q.Betypesf(3) == '火力' and ctl.mismatched_types() == [0]

# -- deleting set points, saving ---------------------------------------------------------------------

def test_delete_a_set_point_and_restore_it(ctl:PlaybackController) -> None:
    q:Any = ctl.aw.qmc
    ctl.sync_background()
    ctl.delete_group([2])                            # the fire change at 200s
    assert q.backgroundEvents == [100, 100, 300, 400] and q.backgroundEtypes == [0, 3, 3, 0]
    assert ctl.any_modified() and ctl.groups() == [[0, 1], [2], [3]]
    ctl.restore_all()
    assert q.backgroundEvents == [100, 100, 200, 300, 400] and q.backgroundEvalues == [8.0, 10.0, 8.0, 6.0, 9.0]
    assert not ctl.any_modified()

def test_an_executed_set_point_cannot_be_deleted(ctl:PlaybackController) -> None:
    q:Any = ctl.aw.qmc
    ctl.sync_background()
    start_roast(ctl, 250)
    ctl.delete_group([2])
    assert len(q.backgroundEvents) == 5
    ctl.delete_group([3])                            # still to come
    assert q.backgroundEvents == [100, 100, 200, 400]

def test_saved_copy_holds_deletions_and_hold_times(ctl:PlaybackController, tmp_path:Any) -> None:
    q:Any = ctl.aw.qmc
    source = os.path.join(str(tmp_path), '冰山.alog')
    serialize(source, {'specialevents': [100, 100, 200, 300, 400], 'specialeventstype': [0, 3, 3, 3, 0],
        'specialeventsvalue': [8.0, 10.0, 8.0, 6.0, 9.0], 'specialeventsStrings': [''] * 5, 'roastUUID': 'x'})
    q.backgroundpath = source
    ctl.sync_background()
    ctl.delete_group([3])
    ctl.set_hold([2], 120)
    target = os.path.join(str(tmp_path), '冰山_新.alog')
    assert ctl.save_modified_background(target) == target
    saved = deserialize(target)
    assert saved['specialevents'] == [100, 100, 200, 200, 400] and saved['specialeventstype'] == [0, 3, 3, 0, 0]
    assert 'hold=120' in saved['specialeventsStrings']
    assert deserialize(source)['specialevents'] == [100, 100, 200, 300, 400]

def test_the_roast_being_recorded_notes_the_hold(ctl:PlaybackController) -> None:
    q:Any = ctl.aw.qmc
    ctl.sync_background()
    ctl.set_hold([2], 60)
    start_roast(ctl, 205)
    q.timex = [float(i) for i in range(206)]
    q.specialevents, q.specialeventstype, q.specialeventsStrings = [100, 204], [0, 3], ['', '']
    q.replayedBackgroundEvents = {0, 1, 2, 3}
    ctl.watch_hold()
    ctl.watch_hold()
    assert q.specialeventsStrings == ['', 'hold=60']

def test_every_set_point_gets_every_value(ctl:PlaybackController) -> None:
    q:Any = ctl.aw.qmc
    ctl.fill_all = True
    q.backgroundprofile = {'again': 1}
    assert ctl.sync_background()
    # air (0) and fire (3) at every set point; 200 and 300 get the air of 100, 400 gets the fire of 300
    assert q.backgroundEvents == [100, 100, 200, 200, 300, 300, 400, 400]
    assert sorted(zip(q.backgroundEvents, q.backgroundEtypes, q.backgroundEvalues)) == [(100, 0, 8.0), (100, 3, 10.0),
        (200, 0, 8.0), (200, 3, 8.0), (300, 0, 8.0), (300, 3, 6.0), (400, 0, 9.0), (400, 3, 6.0)]
    assert not ctl.any_modified() and not ctl.sync_background()
    ctl.set_event_value(0, 50)                       # the first air value changes: the later set points keep theirs
    assert [ctl.event_value(i) for i in range(8) if q.backgroundEtypes[i] == 0][1:] == [70, 70, 80]


def test_set_points_go_onto_the_roast_at_their_times_after_charge(ctl:PlaybackController) -> None:
    """另存曲線 saves the curve of the roast done: the set points keep their times after CHARGE."""
    # a roast sampled every 2s, CHARGE at its 5th reading (8s), 150 readings (ends 290s after CHARGE)
    roast = {'timex': [2.0*i for i in range(150)], 'timeindex': [4, 0, 0, 0, 0, 0, 140, 0]}
    # the background has them 90, 90, 190, 290 and 390s after its CHARGE (10s)
    events = ctl.set_points_on_roast(roast)
    assert [roast['timex'][i] - 8.0 for i in events[:3]] == [90.0, 90.0, 190.0]
    # DROP was 272s after CHARGE: what lies beyond goes to the last readings before it, each on its own
    assert events[3:] == [139, 140]


def test_insert_a_set_point_between_two(ctl:PlaybackController) -> None:
    qmc:Any = ctl.aw.qmc
    first = ctl.groups()[0]                       # at sample 100, the next one at 200
    new = ctl.insert_group(first)
    assert [qmc.backgroundEvents[i] for i in new] == [150, 150]          # half way, one event per type
    assert sorted(qmc.backgroundEtypes[i] for i in new) == [0, 3]
    assert [ctl.event_value(i) for i in sorted(new, key=lambda i: qmc.backgroundEtypes[i])] == [70, 90]   # the values in force
    assert list(qmc.backgroundEvents) == sorted(qmc.backgroundEvents)    # Artisan relies on the order
    assert ctl.any_modified()
    # none given: after the last one, 30s later
    assert [qmc.backgroundEvents[i] for i in ctl.insert_group()][0] == 430
    # no room between two neighbours
    qmc.backgroundEvents[:] = [100, 101]
    qmc.backgroundEtypes[:] = [0, 0]
    qmc.backgroundEvalues[:] = [5.0, 6.0]
    qmc.backgroundEStrings[:] = ['', '']
    ctl._bg_key = None
    ctl.sync_background()
    assert ctl.insert_group(ctl.groups()[0]) == []

def test_insert_never_before_where_the_roast_is(ctl:PlaybackController) -> None:
    qmc:Any = ctl.aw.qmc
    start_roast(ctl, 180.0)
    new = ctl.insert_group(ctl.groups()[0])       # half way would be 150: the roast is at ctl.now() already
    assert new == [] or qmc.timeB[qmc.backgroundEvents[new[0]]] > ctl.now()

def test_the_edited_table_stays_until_the_roast_is_cleared(ctl:PlaybackController) -> None:
    """另存曲線 pressed after the roast must still find the hold times and the changes."""
    qmc:Any = ctl.aw.qmc
    group = ctl.groups()[1]
    ctl.set_hold(group, 120)
    start_roast(ctl, 20.0)
    ctl.watch_roast_end()
    qmc.timex = [float(i) for i in range(400)]
    qmc.flagstart = False                         # roast over (no DROP marked: nothing is saved by itself)
    ctl.watch_roast_end()
    assert ctl.hold_seconds(ctl.groups()[1]) == 120
    ctl.watch_roast_end()
    assert ctl.hold_seconds(ctl.groups()[1]) == 120
    qmc.timex = []                                # RESET: the roast is gone, the originals come back
    qmc.timeindex[0] = -1
    ctl.watch_roast_end()
    assert ctl.hold_seconds(ctl.groups()[1]) == 0
    assert not ctl.any_modified()


def test_a_temperature_asked_for_is_never_fired_early_and_does_not_creep(ctl:PlaybackController) -> None:
    """By temperature the set point sits on the first background reading at or above the full degree shown."""
    qmc:Any = ctl.aw.qmc
    qmc.replayType = 1
    # readings 0.4 degrees apart, none of them on a full degree: 100.3, 100.7, 101.1 ...
    qmc.temp2B = [200 - (100/60)*t if t <= 60 else 100.3 + (t - 61)*0.4 for t in range(600)]
    qmc.stemp2B = list(qmc.temp2B)
    group = [2]                                   # the event at sample 200
    import math
    start = math.floor(qmc.stemp2B[qmc.backgroundEvents[2]])
    for step in range(1, 6):                      # five times +1: five degrees, not more
        ctl.move_group(group, 1, True)
        at = qmc.stemp2B[qmc.backgroundEvents[2]]
        assert start + step <= at < start + step + 0.4
    for step in range(4, -1, -1):                 # and back down: again on the degree, never below it
        ctl.move_group(group, -1, True)
        at = qmc.stemp2B[qmc.backgroundEvents[2]]
        assert start + step <= at < start + step + 0.4


def test_saved_on_the_roast_the_table_reads_the_same_by_temperature(ctl:PlaybackController) -> None:
    """Replaying by temperature the set points go where the roast reached their degree; they stay apart."""
    qmc:Any = ctl.aw.qmc
    qmc.replayType = 1
    shown = [round(qmc.stemp2B[e]) for e in qmc.backgroundEvents]          # 110, 110, 135, 160, 185
    # this roast: 2s readings, CHARGE at its 3rd, turning point 80C at 60s, then 0.4 C/s (faster than the background)
    times = [2.0*i for i in range(160)]
    bt = [200 - 2.0*t if t <= 60 else 80 + (t - 60)*0.4 for t in times]
    roast = {'timex': times, 'temp2': bt, 'timeindex': [2, 0, 0, 0, 0, 0, 150, 0]}   # DROP at 176C
    events = ctl.set_points_on_roast(roast)
    assert [round(bt[k]) for k in events[:4]] == shown[:4]                 # same degrees as in the table
    assert all(bt[k] >= d for k, d in zip(events[:4], shown[:4], strict=True))   # never below them
    assert events[0] == events[1] and events[1] < events[2] < events[3] < events[4]
    assert events[4] == 150                                                # 185C was not reached: at DROP, on its own
    # two set points the roast did not get to stay two set points
    qmc.backgroundEvents[3] = 399                                          # ~184.75C
    events = ctl.set_points_on_roast(roast)
    assert events[3] == 149 and events[4] == 150


def test_the_panel_tells_which_roast_the_curve_is_of() -> None:
    from artisanlib.fugo_playback import curve_origin
    import time as _time
    epoch = int(_time.mktime((2026, 12, 23, 18, 41, 0, 0, 0, -1)))
    own = {'roastbatchnr': 593, 'roastbatchprefix': '#', 'roastepoch': epoch}
    assert curve_origin(own, '衣索比亞_冰山美梨_5kg_#593') == ('曲線：12/23 18:41 烘的 #593', False)
    # named after batch 593 but holding the curve of batch 540: said so
    old = {'roastbatchnr': 540, 'roastbatchprefix': '#', 'roastepoch': epoch}
    text, differs = curve_origin(old, '衣索比亞_冰山美梨_5kg_#593')
    assert differs and '#540' in text and '不是檔名那一鍋' in text
    assert curve_origin(old, '衣索比亞_冰山美梨_5kg') == ('曲線：12/23 18:41 烘的 #540', False)
    assert curve_origin(None, 'x') == ('', False)


def test_a_typed_temperature_is_taken_to_the_tenth(ctl:PlaybackController) -> None:
    qmc:Any = ctl.aw.qmc
    qmc.replayType = 1
    qmc.temp2B = [200 - (100/60)*t if t <= 60 else 100.3 + (t - 61)*0.4 for t in range(600)]
    qmc.stemp2B = list(qmc.temp2B)
    now = qmc.stemp2B[qmc.backgroundEvents[2]]
    for wanted in (now + 3.2, now - 2.6):
        wanted = round(wanted, 1)
        ctl.move_group([2], wanted - qmc.stemp2B[qmc.backgroundEvents[2]], True, target=wanted)
        at = qmc.stemp2B[qmc.backgroundEvents[2]]
        assert wanted - 1e-6 <= at < wanted + 0.4
