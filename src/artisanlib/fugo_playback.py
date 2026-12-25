#
# ABOUT
# FUGO CAFFE modification of Artisan (Coffed 5kg):
#   requirement 2  pause background event playback (manual takeover) and resume it
#   requirement 3  edit the not yet executed background playback events while roasting (list in the right hand panel)
#
# Everything here drives Artisan's own machinery and adds no communication of its own:
#   pause/resume   qmc.turn_playback_event_OFF() / qmc.turn_playback_event_ON()
#   manual values  aw.moveslider() + aw.sliderReleased(force=True), exactly what a slider move does
#   set points     the background event lists qmc.backgroundEvents / qmc.backgroundEvalues that
#                  qmc.playbackevent() reads on every sample
#
# Integration point in the original Artisan code (keep on upstream merges):
#   artisanlib/main.py   install_playback_panel(appWindow) right after the ApplicationWindow is created
#
# install_playback_panel() also moves Artisan's temperature readouts to a row above the chart (move_readouts_above_chart)
#
# LICENSE
# This program or module is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.

import bisect
import logging
import math
import os
import time
import re
import shutil
import uuid
from collections.abc import Sequence
from typing import Any, Final, TYPE_CHECKING

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtGui import QColor, QPen
from PyQt6.QtWidgets import (QAbstractItemView, QDoubleSpinBox, QFrame, QScrollArea, QStyledItemDelegate, QBoxLayout, QDockWidget, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
    QFileDialog, QMessageBox, QPushButton, QSizePolicy, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from artisanlib.fugo_beans import parse_name, split_version
from artisanlib.util import deserialize, serialize, decodeLocalStrict, encodeLocalStrict, getDataDirectory

if TYPE_CHECKING:
    from artisanlib.main import ApplicationWindow # pylint: disable=unused-import

from artisanlib.fugo_kvalue import fire_type, k_pair, k_text, k_value, log_row, phases, three_stages
from artisanlib.fugo_style import (GREEN, GREEN_EDGE, ROW_CHANGED, ROW_DONE, ROW_DONE_TEXT, ROW_EDIT, corner_frame, panel_sheet,
    set_props)

_log: Final[logging.Logger] = logging.getLogger(__name__)

REFRESH_MS: Final[int] = 300
VALUE_STEP: Final[int] = 5   # +/- buttons change a value by this much
TIME_STEP: Final[int] = 5    # +/- buttons move an event by this many seconds
TEMP_STEP: Final[int] = 1    # +/- buttons move an event by this many degrees of the background temperature

# event types not shown in the panel (they are still replayed and recorded by Artisan as set up)
# event type names FUGO used in older profiles -> the name used now. A background using an old name is taken as
# the new one when loaded (in memory; the file is not touched), as Artisan replays only event types named alike.
NAME_ALIASES: Final[dict[str, str]] = {'火電': '火力'}
HOLD_STEP: Final[int] = 10      # seconds per press of the hold time buttons
HOLD_MAX: Final[int] = 1800
_HOLD_TAG: Final[re.Pattern[str]] = re.compile(r'\s*hold=(\d+)')   # kept in the description of a background event
HIDDEN_EVENT_NAMES: Final[tuple[str, ...]] = ('滾筒', 'Drum')

# FUGO CAFFE design tokens
NAVY: Final[str] = '#20275E'
NAVY_HOVER: Final[str] = '#2C3576'
SUCCESS: Final[str] = '#2E7D62'
WARNING: Final[str] = '#B4802A'
INK: Final[str] = '#33384A'
INK_MUTED: Final[str] = '#6E748C'
PAPER: Final[str] = '#F0F3F3'
SUNKEN: Final[str] = '#EBEFF1'
CYAN_100: Final[str] = '#DFF3FB'
HAN_FONT: Final[str] = '"Noto Sans TC", "Microsoft JhengHei", sans-serif'
MONO_FONT: Final[str] = '"IBM Plex Mono", Consolas, monospace'

PANEL_STYLE: Final[str] = (
    f'QWidget {{ font-family: {HAN_FONT}; color: {INK}; font-size: 14px; }}'
    f'QPushButton {{ background: #FFFFFF; color: {NAVY}; border: 1px solid rgba(32,39,94,0.28); border-radius: 8px; padding: 6px 10px; }}'
    f'QPushButton:hover {{ border-color: {NAVY}; background: #ECEEF6; }}'
    f'QPushButton:disabled {{ color: {INK_MUTED}; background: #DCE2E5; border-color: transparent; }}'
    f'QPushButton#primary {{ background: {NAVY}; color: #FFFFFF; border: none; font-size: 18px; font-weight: 600; padding: 12px; }}'
    f'QPushButton#primary:hover {{ background: {NAVY_HOVER}; }}'
    f'QPushButton#primary:disabled {{ background: #DCE2E5; color: {INK_MUTED}; }}'
    f'QPushButton#step {{ font-family: {MONO_FONT}; font-size: 20px; font-weight: 600; min-width: 40px; max-width: 40px; min-height: 40px; padding: 0; }}'
    f'QSpinBox {{ font-family: {MONO_FONT}; font-size: 22px; font-weight: 600; color: {NAVY}; background: {SUNKEN};'
    ' border: 1px solid rgba(32,39,94,0.28); border-radius: 8px; padding: 4px; min-height: 30px; min-width: 64px; }'
    'QSpinBox:focus { border-color: #4FC3E9; }')


def format_time(seconds:float) -> str:
    sign = '-' if seconds < 0 else ''
    s = round(abs(seconds))
    return f'{sign}{s // 60:02d}:{s % 60:02d}'

def move_event_index(times:Sequence[float], idx:int, delta_seconds:float, lower:int, upper:int) -> int:
    """New sample index of an event at times[idx] moved by delta_seconds.
    The result stays within [lower, upper] and moves by at least one sample towards the wanted direction if possible."""
    target = times[idx] + delta_seconds
    pos = bisect.bisect_left(times, target)
    if pos >= len(times):
        new_idx = len(times) - 1
    elif pos > 0 and abs(times[pos - 1] - target) <= abs(times[pos] - target):
        new_idx = pos - 1
    else:
        new_idx = pos
    if new_idx == idx and delta_seconds != 0:
        new_idx = idx + (1 if delta_seconds > 0 else -1)
    new_idx = max(lower, min(upper, new_idx))
    return new_idx if lower <= upper else idx


BACKUP_FOLDER: Final[str] = 'fugo_backups'

def backup_curve(path:str) -> str|None:
    """Copies a curve file that is about to be written over into Artisan's data folder (outside the folders the
    file manager lists). Returns the path of the copy, None if it could not be made."""
    try:
        folder = os.path.join(getDataDirectory() or os.path.dirname(path), BACKUP_FOLDER)
        os.makedirs(folder, exist_ok=True)
        stem, ext = os.path.splitext(os.path.basename(path))
        target = os.path.join(folder, f"{stem}_{time.strftime('%Y%m%d_%H%M%S')}{ext}")
        shutil.copy2(path, target)
        return target
    except Exception as e: # pylint: disable=broad-except
        _log.exception(e)
        return None


def curve_origin(profile:Any, stem:str) -> tuple[str, bool]:
    """Which roast the temperature curve of a background is of: ('曲線：12/23 18:41 烘的 #593', False). The flag
    is True if the file is named after a batch (…_#593) but holds the curve of another roast."""
    try:
        if not isinstance(profile, dict):
            return '', False
        nr = int(profile.get('roastbatchnr') or 0)
        batch = f"{decodeLocalStrict(profile.get('roastbatchprefix') or '')}{nr}" if nr else ''
        when = ''
        epoch = profile.get('roastepoch')
        if epoch:
            t = time.localtime(int(epoch))
            when = f'{t.tm_mon}/{t.tm_mday} {t.tm_hour:02d}:{t.tm_min:02d}'
        text = '曲線：' + ' '.join(x for x in (when, '烘的' if when else '', batch) if x) if (when or batch) else ''
        named = re.search(r'_#?(\d+)(?:_\d+)?$', stem)
        differs = bool(named and nr and int(named.group(1)) != nr)
        if differs:
            text += '（不是檔名那一鍋）'
        return text, differs
    except Exception as e: # pylint: disable=broad-except
        _log.exception(e)
        return '', False


saved_copy_hook:Any = None   # called with (source path, target path) after a copy of the background was saved


class PlaybackController:
    """State and operations shared by the panel and the set point dialog."""

    def __init__(self, aw:'ApplicationWindow') -> None:
        self.aw = aw
        self._bg_key:tuple[int, str, int]|None = None
        self.orig_events:list[int] = []
        self.orig_values:list[float] = []
        self._paused_by_us:bool = False   # playback was switched off by the manual takeover
        self._tp_key:object = None
        self._tp_idx:int = 0
        self._was_start:bool = False
        self.orig_strings:list[str] = []
        self.deleted:list[tuple[int, int, float, str]] = []   # original events removed: sample, type, value, description
        self._fg_hold:tuple[set[int], int, int]|None = None   # hold still to be noted in the roast being recorded
        self._hold_until:float|None = None     # roast clock (seconds) at which the running hold ends
        self._hold_sample:int = -1             # background sample of the set point being held
        self._hold_done:set[int] = set()       # samples of the set points whose hold was started or skipped

    # -- state -----------------------------------------------------------------

    def has_background_events(self) -> bool:
        qmc = self.aw.qmc
        return qmc.backgroundprofile is not None and any(0 <= t < 4 for t in qmc.backgroundEtypes)

    def playback_configured(self) -> bool:
        return any(self.aw.qmc.specialeventplayback)

    def is_playing(self) -> bool:
        return bool(self.aw.qmc.backgroundPlaybackEvents) and self.has_background_events()

    def roasting(self) -> bool:
        qmc = self.aw.qmc
        return bool(qmc.flagstart) and qmc.timeindex[0] > -1

    def now(self) -> float:
        return float(self.aw.qmc.timeclock.elapsedMilli())

    # -- requirement 2: pause / resume -------------------------------------------

    def enter_manual(self) -> None:
        qmc = self.aw.qmc
        if self._hold_until is not None:
            # taking over during a hold ends the hold; playback is off already
            self._hold_until = None
            self._paused_by_us = True
            self.aw.sendmessage('手動接手：定時已取消，背景曲線回放暫停')
        elif qmc.backgroundPlaybackEvents:
            qmc.turn_playback_event_OFF()
            self._paused_by_us = True
            self.aw.updatePlaybackIndicatorSignal.emit()
            self.aw.sendmessage('手動接手：背景曲線回放已暫停')

    def resume_playback(self, after_hold:bool = False) -> None:
        qmc = self.aw.qmc
        self._hold_until = None
        if not qmc.backgroundPlaybackEvents:
            # marks every event before NOW as done, so playback continues with the next pending event
            qmc.turn_playback_event_ON()
            if self.temp_phase():
                # Artisan marks the events done by time; replaying by temperature the events the roast
                # has not yet reached by temperature must stay pending (and those already passed are done)
                qmc.replayedBackgroundEvents = {i for i, idx in enumerate(qmc.backgroundEvents)
                    if 0 <= idx < len(qmc.timeB) and self.index_passed(idx)}
            self._paused_by_us = False
            self.aw.updatePlaybackIndicatorSignal.emit()
            # set points passed meanwhile do not start their hold afterwards
            self._hold_done.update(qmc.backgroundEvents[g[0]] for g in self.groups() if all(self.executed(i) for i in g))
            restored = self.restore_curve_values()
            self.aw.sendmessage(('定時結束' if after_hold else '接回曲線') + f'：依{self.replay_mode()}繼續回放' +
                (f'，已調到 {restored}' if restored else ''))

    # -- hold: a set point keeps its values for a fixed time, whatever the temperature does ------------

    def hold_seconds(self, group:Sequence[int]) -> int:
        strings = self.aw.qmc.backgroundEStrings
        found = [int(m.group(1)) for i in group if i < len(strings) for m in [_HOLD_TAG.search(str(strings[i]))] if m]
        return max(found, default=0)

    def set_hold(self, group:Sequence[int], seconds:int) -> list[int]:
        """Sets the hold time of a set point (0 removes it). A set point with a hold gets a value of every type,
        as it forces all of them. Returns the event indices of the set point afterwards."""
        if not group or any(self.executed(i) for i in group):
            return list(group)
        qmc = self.aw.qmc
        seconds = max(0, min(HOLD_MAX, int(seconds)))
        sample = qmc.backgroundEvents[group[0]]
        if seconds > 0:
            for etype in self.editable_types():
                self.ensure_event(sample, etype)
        group = [i for i in self.event_rows() if qmc.backgroundEvents[i] == sample]
        for k, i in enumerate(group):
            text = _HOLD_TAG.sub('', str(qmc.backgroundEStrings[i])).strip()
            qmc.backgroundEStrings[i] = (f'{text} hold={seconds}'.strip() if k == 0 and seconds > 0 else text)
        return group

    def finish_hold(self) -> None:
        """The hold time is over: the set point following the held one is executed at once, whether the roast has
        reached its temperature or not (so it can never be missed). From there on playback continues as usual."""
        qmc = self.aw.qmc
        self._hold_until = None
        following = [g for g in self.groups() if qmc.backgroundEvents[g[0]] > self._hold_sample]
        qmc.turn_playback_event_ON()
        self._paused_by_us = False
        self.aw.updatePlaybackIndicatorSignal.emit()
        if not following:
            qmc.replayedBackgroundEvents = set(range(len(qmc.backgroundEvents)))
            self.aw.sendmessage('定時結束：後面沒有設定點了')
            return
        sample = qmc.backgroundEvents[following[0][0]]
        # everything up to and including that set point counts as done; the later ones stay pending
        qmc.replayedBackgroundEvents = {i for i, idx in enumerate(qmc.backgroundEvents) if idx <= sample}
        changed:list[str] = []
        for etype in self.editable_types():
            value = self.carried_value(sample, etype)
            if qmc.etypesf(etype) == qmc.Betypesf(etype) and int(self.aw.eventslidervalues[etype]) != value:
                self.aw.moveslider(etype, value, forceLCDupdate=True)
                self.aw.sliderReleased(etype, force=True)
                changed.append(f'{qmc.etypesf(etype)} {value}')
        self.aw.sendmessage('定時結束：直接執行下一個設定點' + (f'（{"、".join(changed)}）' if changed else '') +
            f'，之後依{self.replay_mode()}繼續')

    def note_hold_in_roast(self) -> None:
        """Writes hold=<seconds> into the description of the event the held set point produced in the running roast."""
        if self._fg_hold is None:
            return
        qmc = self.aw.qmc
        types, seconds, since = self._fg_hold
        for k in range(len(qmc.specialevents) - 1, -1, -1):
            if qmc.specialevents[k] < since:
                break
            if qmc.specialeventstype[k] in types and k < len(qmc.specialeventsStrings):
                text = _HOLD_TAG.sub('', str(qmc.specialeventsStrings[k])).strip()
                qmc.specialeventsStrings[k] = f'{text} hold={seconds}'.strip()
                self._fg_hold = None
                break

    def holding(self) -> bool:
        return self._hold_until is not None

    def hold_left(self) -> float:
        return 0.0 if self._hold_until is None else max(0.0, self._hold_until - self.now())

    def watch_hold(self) -> None:
        """Called periodically. Starts the hold of a set point Artisan just fired: playback is switched off for
        that time, so nothing else is sent. When the time is over playback continues from where the roast is then."""
        qmc = self.aw.qmc
        try:
            if not self.roasting():
                self._hold_until = None
                self._hold_done = set()
            elif self._hold_until is not None:
                self.note_hold_in_roast()
                if self.now() >= self._hold_until:
                    self.finish_hold()
            elif self.is_playing():
                for group in self.groups():
                    sample = qmc.backgroundEvents[group[0]]
                    seconds = self.hold_seconds(group)
                    if seconds > 0 and sample not in self._hold_done and all(i in qmc.replayedBackgroundEvents for i in group):
                        self._hold_done.add(sample)
                        self._hold_until = self.now() + seconds
                        self._hold_sample = sample
                        # the roast being recorded notes the hold too, so it is there when this roast serves as background
                        self._fg_hold = ({int(qmc.backgroundEtypes[i]) for i in group}, seconds, max(0, len(qmc.timex) - 4))
                        qmc.turn_playback_event_OFF()
                        self._paused_by_us = True # so playback is on again for the next roast whatever happens
                        self.aw.updatePlaybackIndicatorSignal.emit()
                        self.aw.sendmessage(f'定時 {format_time(seconds)}：這段時間只看時間，不看溫度')
                        break
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)

    # -- event type names -----------------------------------------------------------------------------

    def unify_names(self) -> None:
        """Old names of the loaded background become the current ones (火電 -> 火力)."""
        qmc = self.aw.qmc
        try:
            for t in range(min(4, len(qmc.Betypes))):
                new = NAME_ALIASES.get(str(qmc.Betypes[t]))
                if new is not None and qmc.etypesf(t) == new:
                    qmc.Betypes[t] = new
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)

    def mismatched_types(self) -> list[int]:
        """Replayed event types named differently in the background and the current setup: Artisan skips those."""
        qmc = self.aw.qmc
        used = {qmc.backgroundEtypes[i] for i in self.event_rows()}
        return [t for t in sorted(used) if qmc.etypesf(t) != qmc.Betypesf(t)]

    def align_names(self) -> None:
        """Takes the current event type names for the loaded background (in memory only), so Artisan replays them."""
        qmc = self.aw.qmc
        for t in self.mismatched_types():
            qmc.Betypes[t] = qmc.etypesf(t)

    def curve_values(self) -> dict[int, int]:
        """Per replayed event type the value the background curve holds right now (its last event already passed)."""
        qmc = self.aw.qmc
        latest:dict[int, tuple[int, int]] = {}
        n = min(len(qmc.backgroundEvents), len(qmc.backgroundEtypes), len(qmc.backgroundEvalues))
        for i in range(n):
            etype = qmc.backgroundEtypes[i]
            idx = qmc.backgroundEvents[i]
            if (0 <= etype < 4 and qmc.specialeventplayback[etype] and 0 <= idx < len(qmc.timeB)
                    and (qmc.timeindexB[6] == 0 or idx <= qmc.timeindexB[6])
                    and (i in qmc.replayedBackgroundEvents or self.index_passed(idx))
                    and (etype not in latest or idx >= latest[etype][0])):
                latest[etype] = (idx, self.event_value(i))
        return {etype: value for etype, (_idx, value) in latest.items()}

    def restore_curve_values(self) -> str:
        """Resuming playback: fire, air, ... go back at once to the values of the curve at this point of the roast.
        Sent through Artisan's own slider path, as a manual change would be. Returns a text of what was changed."""
        if not self.roasting():
            return ''
        qmc = self.aw.qmc
        changed:list[str] = []
        for etype, value in sorted(self.curve_values().items()):
            # as in Artisan's playback: only event types named the same in the background and the current setup
            if qmc.etypesf(etype) == qmc.Betypesf(etype) and int(self.aw.eventslidervalues[etype]) != value:
                self.aw.moveslider(etype, value, forceLCDupdate=True)
                self.aw.sliderReleased(etype, force=True)
                changed.append(f'{qmc.etypesf(etype)} {value}')
        return '、'.join(changed)

    def toggle(self) -> None:
        if self.aw.qmc.backgroundPlaybackEvents or self.holding():
            self.enter_manual()
        else:
            self.resume_playback()

    def user_moved_slider(self) -> None:
        """The operator moved a slider by hand: while roasting with playback on this is a manual takeover."""
        if self.roasting() and (self.is_playing() or self.holding()):
            self.enter_manual()

    def set_slider(self, n:int, value:int) -> None:
        """Send a manual value through Artisan's own slider path (records the event and fires the slider action)."""
        aw = self.aw
        if aw.qmc.etypesf(n) not in HIDDEN_EVENT_NAMES:
            self.user_moved_slider()   # the drum is not replayed: setting it is no takeover
        value = max(aw.eventslidermin[n], min(aw.eventslidermax[n], int(value)))
        aw.moveslider(n, value, forceLCDupdate=True)
        aw.sliderReleased(n, force=True)

    # -- requirement 3: set points -------------------------------------------------

    def sync_background(self) -> bool:
        """Takes a snapshot of the original events whenever another background got loaded. Returns True on change."""
        qmc = self.aw.qmc
        key = (id(qmc.backgroundprofile), str(qmc.backgroundpath), len(qmc.backgroundEvents))
        if key != self._bg_key:
            self._bg_key = key
            self.orig_events = [int(e) for e in qmc.backgroundEvents]
            self.orig_values = [float(v) for v in qmc.backgroundEvalues]
            self.orig_strings = [str(x) for x in qmc.backgroundEStrings]
            self.deleted = []
            self.unify_names()
            if self.fill_all:
                self.fill_set_points()
            return True
        return False

    fill_all:bool = True

    def fill_set_points(self) -> int:
        """Every set point gets a value of its own for every type (the one in force there), so that each can be set
        without regard to the set points before it. A type without any earlier value stays open. The values filled in
        are part of the baseline: they do not count as modifications. Returns the number of values added."""
        qmc = self.aw.qmc
        types = self.editable_types()
        added = 0
        for sample in sorted({int(qmc.backgroundEvents[i]) for i in self.event_rows()}):
            for etype in types:
                events = [i for i in range(len(qmc.backgroundEvents)) if qmc.backgroundEtypes[i] == etype]
                if any(qmc.backgroundEvents[i] == sample for i in events):
                    continue
                before = [i for i in events if qmc.backgroundEvents[i] < sample]
                if before:
                    last = max(before, key=lambda i: (qmc.backgroundEvents[i], i))
                    self._insert(sample, etype, float(qmc.backgroundEvalues[last]), '', original=True)
                    added += 1
        return added

    def event_rows(self) -> list[int]:
        """Indices of the background events listed for editing: those of the event types set up for playback."""
        qmc = self.aw.qmc
        flags = qmc.specialeventplayback if self.playback_configured() else [True]*4
        n = min(len(qmc.backgroundEvents), len(qmc.backgroundEtypes), len(qmc.backgroundEvalues))
        return [i for i in range(n) if 0 <= qmc.backgroundEtypes[i] < 4 and flags[qmc.backgroundEtypes[i]]
                    and qmc.Betypesf(qmc.backgroundEtypes[i]) not in HIDDEN_EVENT_NAMES
                    and 0 <= qmc.backgroundEvents[i] < len(qmc.timeB)]

    def editable_types(self) -> list[int]:
        """Event types every set point offers for editing: those of the listed events."""
        qmc = self.aw.qmc
        return sorted({qmc.backgroundEtypes[i] for i in self.event_rows()})

    def carried_value(self, sample:int, etype:int) -> int:
        """Value of a type in force at a sample of the background: that of its last event before, else the slider's."""
        qmc = self.aw.qmc
        before = [i for i in range(len(qmc.backgroundEvents)) if qmc.backgroundEtypes[i] == etype and qmc.backgroundEvents[i] <= sample]
        if before:
            return self.event_value(max(before, key=lambda i: (qmc.backgroundEvents[i], i)))
        return int(self.aw.eventslidervalues[etype])

    def _remap(self, shift:Any) -> None:
        qmc = self.aw.qmc
        qmc.replayedBackgroundEvents = {shift(i) for i in qmc.replayedBackgroundEvents if shift(i) is not None}
        qmc.beepedBackgroundEvents = {shift(i) for i in getattr(qmc, 'beepedBackgroundEvents', set()) if shift(i) is not None}
        self._bg_key = (id(qmc.backgroundprofile), str(qmc.backgroundpath), len(qmc.backgroundEvents))

    def ensure_event(self, sample:int, etype:int) -> int:
        """Index of the event of a type at a sample of the background. If there is none it is added, holding the
        value in force there, and placed so that the events stay in the order of the curve (Artisan relies on it)."""
        qmc = self.aw.qmc
        for i in range(len(qmc.backgroundEvents)):
            if qmc.backgroundEvents[i] == sample and qmc.backgroundEtypes[i] == etype:
                return i
        return self._insert(sample, etype, qmc.eventsExternal2InternalValue(self.carried_value(sample, etype)), '', original=False)

    def _insert(self, sample:int, etype:int, value:float, text:str, original:bool) -> int:
        qmc = self.aw.qmc
        pos = bisect.bisect_right([int(e) for e in qmc.backgroundEvents], sample)
        qmc.backgroundEvents.insert(pos, sample)
        qmc.backgroundEtypes.insert(pos, etype)
        qmc.backgroundEvalues.insert(pos, value)
        qmc.backgroundEStrings.insert(pos, text)
        self.orig_events.insert(pos, sample if original else -1) # -1: not part of the original background
        self.orig_values.insert(pos, value if original else 0.0)
        self.orig_strings.insert(pos, text if original else '')
        self._remap(lambda i: i + 1 if i >= pos else i)
        return pos

    def insert_group(self, after:Sequence[int]|None = None) -> list[int]:
        """Adds a set point: half way between the one given and the one following it (after the last one: 30s
        later; none given: after the last one), never before where the roast is now. It starts with the values in
        force there, one of every type. Returns its event indices, [] if there is no room."""
        qmc = self.aw.qmc
        types = self.editable_types()
        if not types or not qmc.timeB:
            return []
        times = [float(t) for t in qmc.timeB]
        groups = self.groups()
        if not after and groups:
            after = groups[-1]
        last = qmc.timeindexB[6] if qmc.timeindexB[6] > 0 else len(times) - 1
        low = int(qmc.backgroundEvents[after[0]]) if after else max(0, qmc.timeindexB[0])
        following = [int(qmc.backgroundEvents[g[0]]) for g in groups if int(qmc.backgroundEvents[g[0]]) > low]
        if following:
            sample = bisect.bisect_left(times, (times[low] + times[min(following)]) / 2)
            high = min(following)
        else:
            sample = bisect.bisect_left(times, times[low] + 30)
            high = last + 1
        if self.roasting():   # what the roast has passed already cannot be set any more
            sample = max(sample, bisect.bisect_right(times, self.now() + 2))
        sample = max(low + 1, sample)
        if sample >= high or sample > last:
            return []
        for etype in types:
            self.ensure_event(sample, etype)
        return [i for i in self.event_rows() if qmc.backgroundEvents[i] == sample]

    def delete_group(self, group:Sequence[int]) -> None:
        """Removes a set point that was not executed yet. 全部還原 brings it back."""
        if not group or any(self.executed(i) for i in group):
            return
        qmc = self.aw.qmc
        for i in sorted(group, reverse=True):
            if i < len(self.orig_events) and self.orig_events[i] >= 0:
                self.deleted.append((self.orig_events[i], int(qmc.backgroundEtypes[i]), self.orig_values[i], self.orig_strings[i]))
            self._remove_event(i)

    def _remove_event(self, pos:int) -> None:
        qmc = self.aw.qmc
        for series in (qmc.backgroundEvents, qmc.backgroundEtypes, qmc.backgroundEvalues, qmc.backgroundEStrings,
                self.orig_events, self.orig_values, self.orig_strings):
            if pos < len(series):
                del series[pos]
        self._remap(lambda i: None if i == pos else (i - 1 if i > pos else i))

    def _restore_originals(self, keep_executed:bool) -> None:
        qmc = self.aw.qmc
        for i in range(min(len(self.orig_events), len(qmc.backgroundEvents)) - 1, -1, -1):
            if keep_executed and qmc.flagstart and self.executed(i):
                continue
            if self.orig_events[i] < 0:
                self._remove_event(i)
            else:
                qmc.backgroundEvents[i] = self.orig_events[i]
                qmc.backgroundEvalues[i] = self.orig_values[i]
                qmc.backgroundEStrings[i] = self.orig_strings[i]
        for sample, etype, value, text in sorted(self.deleted):
            pos = self._insert(sample, etype, value, text, original=True)
            if keep_executed and qmc.flagstart and self.index_passed(sample):
                qmc.replayedBackgroundEvents.add(pos)   # the roast is past it: it must not fire now
        self.deleted = []

    def charge_time(self) -> float:
        qmc = self.aw.qmc
        return float(qmc.timeB[qmc.timeindexB[0]]) if qmc.timeindexB[0] > -1 and len(qmc.timeB) > qmc.timeindexB[0] else 0.0

    def event_time(self, i:int) -> float:
        """Roast time (seconds after CHARGE) of background event i."""
        qmc = self.aw.qmc
        return float(qmc.timeB[qmc.backgroundEvents[i]]) - self.charge_time()

    def event_value(self, i:int) -> int:
        return int(self.aw.qmc.eventsInternal2ExternalValue(self.aw.qmc.backgroundEvalues[i]))

    # -- replay by temperature ------------------------------------------------------

    def replay_mode(self) -> str:
        return {0: '時間', 1: '豆溫', 2: '出風溫', 3: '時間／豆溫', 4: '時間／出風溫'}.get(int(self.aw.qmc.replayType), '時間')

    def by_temperature(self) -> bool:
        return self.aw.qmc.replayType in {1, 2}

    def trigger_series(self) -> Sequence[float]:
        """Background temperatures Artisan compares against when replaying by temperature (BT, or ET if set so)."""
        qmc = self.aw.qmc
        if qmc.replayType in {2, 4}:
            return qmc.stemp1B if len(qmc.stemp1B) == len(qmc.timeB) else qmc.temp1B
        return qmc.stemp2B if len(qmc.stemp2B) == len(qmc.timeB) else qmc.temp2B

    def current_temp(self) -> float|None:
        qmc = self.aw.qmc
        series = qmc.ctemp1 if qmc.replayType in {2, 4} else qmc.ctemp2
        if len(series) > 0 and series[-1] is not None and series[-1] != -1:
            return float(series[-1])
        return None

    def background_tp(self) -> int:
        """Index of the turning point of the background (lowest trigger temperature between CHARGE and DROP)."""
        qmc = self.aw.qmc
        series = self.trigger_series()
        start = max(0, qmc.timeindexB[0])
        end = qmc.timeindexB[6] if qmc.timeindexB[6] > start else len(series) - 1
        if end <= start or len(series) <= end:
            return start
        key = (self._bg_key, int(qmc.replayType))
        if key != self._tp_key:
            self._tp_key = key
            self._tp_idx = start + min(range(end - start + 1), key=lambda k: series[start + k])
        return self._tp_idx

    def temp_phase(self) -> bool:
        """True if Artisan currently triggers events by temperature (set so, roasting and past the turning point)."""
        qmc = self.aw.qmc
        return self.by_temperature() and bool(qmc.flagstart) and qmc.TPalarmtimeindex is not None and self.current_temp() is not None

    def event_temp(self, i:int) -> float|None:
        series = self.trigger_series()
        idx = self.aw.qmc.backgroundEvents[i]
        if 0 <= idx < len(series) and series[idx] is not None and series[idx] != -1:
            return float(series[idx])
        return None

    def index_passed(self, idx:int) -> bool:
        """True if the roast is already beyond the background sample idx (by temperature after TP, else by time)."""
        qmc = self.aw.qmc
        if self.temp_phase() and idx > self.background_tp():
            current = self.current_temp()
            series = self.trigger_series()
            return current is not None and idx < len(series) and float(series[idx]) <= current
        return float(qmc.timeB[idx]) <= self.now()

    def executed(self, i:int) -> bool:
        qmc = self.aw.qmc
        if not qmc.flagstart:
            return False
        if i in qmc.replayedBackgroundEvents:
            return True
        if qmc.backgroundPlaybackEvents and qmc.replayType != 0:
            # replay by temperature: an event is pending until Artisan really fired it
            return False
        return self.index_passed(qmc.backgroundEvents[i])

    def modified(self, i:int) -> bool:
        qmc = self.aw.qmc
        return (i < len(self.orig_events) and
            (qmc.backgroundEvents[i] != self.orig_events[i] or abs(qmc.backgroundEvalues[i] - self.orig_values[i]) > 1e-9
                or str(qmc.backgroundEStrings[i]) != self.orig_strings[i]))

    def any_modified(self) -> bool:
        return bool(self.deleted) or any(self.modified(i) for i in range(min(len(self.orig_events), len(self.aw.qmc.backgroundEvents))))

    def original_text(self, i:int) -> str:
        qmc = self.aw.qmc
        if self.orig_events[i] < 0:
            return '新增'
        t = float(qmc.timeB[self.orig_events[i]]) - self.charge_time()
        return f'{format_time(t)}・{int(qmc.eventsInternal2ExternalValue(self.orig_values[i]))}'

    def set_event_value(self, i:int, value:int) -> None:
        if self.executed(i):
            return
        qmc = self.aw.qmc
        etype = qmc.backgroundEtypes[i]
        value = max(self.aw.eventslidermin[etype], min(self.aw.eventslidermax[etype], int(value)))
        qmc.backgroundEvalues[i] = qmc.eventsExternal2InternalValue(value)

    def groups(self) -> list[list[int]]:
        """Set points: the listed events ordered along the curve, events at the very same sample form one set point."""
        qmc = self.aw.qmc
        result:list[list[int]] = []
        for i in sorted(self.event_rows(), key=lambda j: (qmc.backgroundEvents[j], j)):
            if result and qmc.backgroundEvents[result[-1][0]] == qmc.backgroundEvents[i]:
                result[-1].append(i)
            else:
                result.append([i])
        return result

    def _limits(self, group:Sequence[int]) -> tuple[int, int]:
        """Range of sample indices the events of group may be moved to."""
        qmc = self.aw.qmc
        idx = qmc.backgroundEvents[group[0]]
        lower, upper = 0, len(qmc.timeB) - 1
        for i in group:
            etype = qmc.backgroundEtypes[i]
            same = [qmc.backgroundEvents[j] for j in range(len(qmc.backgroundEvents)) if j not in group and qmc.backgroundEtypes[j] == etype]
            lower = max([lower] + [e + 1 for e in same if e <= idx and e + 1 <= idx])
            upper = min([upper] + [e - 1 for e in same if e > idx])
        if qmc.timeindexB[6] > 0:
            upper = min(upper, qmc.timeindexB[6])
        if qmc.flagstart:
            # never to where the roast already is
            if self.temp_phase():
                series = self.trigger_series()
                current = self.current_temp()
                first = self.background_tp() + 1
                while current is not None and first < len(series) and float(series[first]) <= current + 0.5:
                    first += 1
                lower = max(lower, first)
            else:
                lower = max(lower, bisect.bisect_right([float(t) for t in qmc.timeB], self.now() + 1))
        return lower, upper

    @staticmethod
    def _first_reading_at(series:Sequence[float], idx:int, target:float, lower:int, upper:int) -> int:
        """Sample of the first reading at or above target, looking from idx along the rising curve."""
        current = float(series[idx])
        if target > current:
            for j in range(idx + 1, min(upper, len(series) - 1) + 1):
                if float(series[j]) >= target:
                    return j
            return upper
        new_idx = idx
        for j in range(min(idx - 1, len(series) - 1), lower - 1, -1):
            if float(series[j]) < target:
                break
            new_idx = j
        return new_idx

    def move_group(self, group:Sequence[int], delta:float, by_temp:bool = False, target:float|None = None) -> None:
        """Moves a set point by delta seconds, or by delta degrees of the background temperature.
        It cannot pass its neighbours of the same type, the point the roast is at or DROP."""
        if not group or any(self.executed(i) for i in group):
            return
        qmc = self.aw.qmc
        idx = qmc.backgroundEvents[group[0]]
        lower, upper = self._limits(group)
        if lower > upper:
            return
        if by_temp:
            series = self.trigger_series()
            if not 0 <= idx < len(series):
                return
            # the set point goes to the first reading of the background at or above the temperature wanted:
            # Artisan fires it once the bean is as warm as that reading, so never before the temperature shown.
            # A step goes to the next full degree (no creeping by the spacing of the readings); a typed
            # temperature (target) is taken as it is, to the tenth of a degree.
            current = float(series[idx])
            if target is None:
                target = (math.floor(current + 1e-9) + delta) if delta > 0 else (math.ceil(current - 1e-9) + delta)
            new_idx = self._first_reading_at(series, idx, float(target), lower, upper)
            if new_idx == idx and delta < 0:   # already the first reading at that degree: one degree further down
                new_idx = self._first_reading_at(series, idx, float(target) - 1, lower, upper)
                if new_idx == idx:
                    new_idx = max(lower, idx - 1)
            new_idx = max(lower, min(upper, new_idx))
        else:
            new_idx = move_event_index([float(t) for t in qmc.timeB], idx, delta, lower, upper)
        for i in group:
            qmc.backgroundEvents[i] = new_idx

    def move_event(self, i:int, delta_seconds:float) -> None:
        self.move_group([i], delta_seconds)

    def restore_all(self) -> None:
        self._restore_originals(keep_executed=True)

    def redraw(self) -> None:
        try:
            self.aw.qmc.redraw_keep_view(recomputeAllDeltas=False)
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)

    # -- save the modified events as a new background after the roast ------------------

    def modified_background_path(self) -> str|None:
        qmc = self.aw.qmc
        path = str(qmc.backgroundpath)
        if not path or not os.path.isfile(path):
            return None
        folder, name = os.path.split(path)
        stem, ext = os.path.splitext(name)
        batch = f'{qmc.roastbatchprefix}{qmc.roastbatchnr}' if qmc.roastbatchnr else 'modified'
        batch = ''.join('-' if ch in '\\/:*?"<>|' else ch for ch in batch) # characters not allowed in Windows file names
        # a version of a version is named after the bean, not after the former version:
        # 國家_豆名_5kg_#540 modified in batch 556 becomes 國家_豆名_5kg_#556 (see artisanlib/fugo_beans.py)
        parsed = parse_name(stem)
        if parsed is not None and parsed['version']:
            stem = stem[:len(stem) - len(str(parsed['version'])) - 1]
        elif parsed is None:
            stem = split_version(stem)[0]
        candidate = os.path.join(folder, f'{stem}_{batch}{ext or ".alog"}')
        n = 2
        while os.path.exists(candidate):
            candidate = os.path.join(folder, f'{stem}_{batch}_{n}{ext or ".alog"}')
            n += 1
        return candidate

    def save_modified_background(self, target:str|None = None) -> str|None:
        """Writes a copy of the background profile holding the set points as they are now: changed, added and
        removed ones and the hold times. The original file is never touched."""
        qmc = self.aw.qmc
        if target is None:
            target = self.modified_background_path()
        if target is None:
            return None
        self.saved_roast = False
        profile = self.roast_profile()
        if profile is not None:
            # the curve saved is the roast just done, with the set points of the table at their times after CHARGE
            events = self.set_points_on_roast(profile)
            self.saved_roast = True
        else:   # no roast in memory (set points edited before roasting): the curve of the background itself
            profile = deserialize(str(qmc.backgroundpath))
            events = [int(e) for e in qmc.backgroundEvents]
        if not profile:
            return None
        profile['specialevents'] = events
        profile['specialeventstype'] = [int(t) for t in qmc.backgroundEtypes]
        profile['specialeventsvalue'] = [float(v) for v in qmc.backgroundEvalues]
        profile['specialeventsStrings'] = [encodeLocalStrict(s) for s in qmc.backgroundEStrings]
        if isinstance(profile.get('etypes'), list): # the copy carries the current names (火電 -> 火力)
            profile['etypes'] = [encodeLocalStrict(NAME_ALIASES.get(decodeLocalStrict(n), decodeLocalStrict(n))) for n in profile['etypes']]
        profile['roastUUID'] = uuid.uuid4().hex # a profile of its own
        self.backup = None
        if os.path.isfile(target):   # a file written over (the original, if asked for) is kept as a backup first
            self.backup = backup_curve(target)
            if self.backup is None:
                return None          # no backup, no overwriting
        serialize(target, profile)
        if saved_copy_hook is not None:
            try:
                saved_copy_hook(str(qmc.backgroundpath), target)   # the parameters of the bean go along (fugo_schedule)
            except Exception as e: # pylint: disable=broad-except
                _log.exception(e)
        return target

    _restore_due:bool = False      # the roast ended with edited set points: originals to be put back later
    backup:str|None = None         # where the file written over by the last save was kept
    saved_roast:bool = False       # the last copy saved holds the curve of a roast (else that of the background)
    pending_save:str|None = None   # 另存曲線 asked for while roasting: written once the roast is complete

    def roast_profile(self) -> dict[str, Any]|None:
        """The roast in memory, once it is over: its curves are what a saved copy holds. None while there is none
        (nothing recorded, no CHARGE) or while it is still running."""
        qmc = self.aw.qmc
        try:
            if qmc.flagstart or len(qmc.timex) < 10 or qmc.timeindex[0] < 0:
                return None
            return dict(self.aw.getProfile())
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
            return None

    def set_points_on_roast(self, profile:dict[str, Any]) -> list[int]:
        """The set points of the table as events of this roast, so that the table reads the same when the saved
        curve is loaded: replaying by temperature each goes to the first reading of the roast at or above its
        degree (those before the turning point, which Artisan replays by time, keep their time after CHARGE);
        replaying by time each keeps its time after CHARGE. Set points stay apart and in their order, also those
        the roast did not get to: these end up on its last readings."""
        qmc = self.aw.qmc
        timex = [float(t) for t in profile.get('timex', [])]
        if not timex:
            return [0 for _ in qmc.backgroundEvents]
        timeindex = list(profile.get('timeindex', [0])) + [0]*8
        first = int(timeindex[0]) if 0 <= int(timeindex[0]) < len(timex) else 0
        last = int(timeindex[6]) if first < int(timeindex[6]) < len(timex) else len(timex) - 1
        charge = timex[first]
        by_et = qmc.replayType in {2, 4}
        smooth = getattr(qmc, 'stemp1' if by_et else 'stemp2', [])
        raw = profile.get('temp1' if by_et else 'temp2', [])
        temps = [float(v) if v is not None else -1.0 for v in (smooth if len(smooth) == len(timex) else raw)]
        by_temp = self.by_temperature() and len(temps) == len(timex)
        tp = min(range(first, last + 1), key=lambda k: temps[k] if temps[k] != -1 else 1e9) if by_temp else first
        tp_b = self.background_tp() if by_temp else -1
        series = self.trigger_series() if by_temp else []

        def by_time(idx:int) -> int:
            t = charge + ((float(qmc.timeB[idx]) - self.charge_time()) if 0 <= idx < len(qmc.timeB) else 0.0)
            k = bisect.bisect_left(timex, t)
            if 0 < k < len(timex) and abs(timex[k - 1] - t) <= abs(timex[k] - t):
                k -= 1
            return k

        samples = sorted({int(e) for e in qmc.backgroundEvents})
        placed:list[int] = []
        for idx in samples:
            if by_temp and idx > tp_b and 0 <= idx < len(series):
                target = round(float(series[idx]), 1)
                k = next((j for j in range(tp + 1, last + 1) if temps[j] >= target), last + 1)
            else:
                k = by_time(idx)
            placed.append(max(first if idx >= max(0, qmc.timeindexB[0]) else 0, k))
        for n in range(1, len(placed)):                      # apart and in order
            placed[n] = max(placed[n], placed[n - 1] + 1)
        for n in range(len(placed) - 1, -1, -1):             # none beyond the end of the roast
            placed[n] = max(0, min(placed[n], last - (len(placed) - 1 - n)))
        where = dict(zip(samples, placed, strict=True))
        return [where[int(e)] for e in qmc.backgroundEvents]

    def log_integrals(self) -> None:
        """The roast is over: its bean and exhaust temperature integrals go into the list of all roasts
        (FUGO_積分紀錄.csv in the folder of the roast records)."""
        qmc = self.aw.qmc
        try:
            # (each over its own stretch here: the list is there to compare roasts with one another)
            roast_args, background_args = k_args(qmc)
            roast = k_value(*roast_args)
            background = k_value(*background_args) if background_args is not None else None
            folder = str(qmc.autosavepath or '')
            if roast is None or not folder or not os.path.isdir(folder):
                return
            now = time.localtime()
            batch = f'{qmc.roastbatchprefix}{qmc.roastbatchnr}' if qmc.roastbatchnr else ''
            name = os.path.splitext(os.path.basename(str(qmc.backgroundpath or '')))[0]
            stages = phases(qmc.timex, qmc.temp2, qmc.timeindex, qmc.temp1)
            params = None
            try:   # the targets this roast was done with
                from artisanlib import fugo_schedule   # pylint: disable=import-outside-toplevel
                from artisanlib.fugo_roastplan import bean_key   # pylint: disable=import-outside-toplevel
                director = next((x for x in fugo_schedule._keep if hasattr(x, 'current_path') and hasattr(x, 'plan')), None)   # pylint: disable=protected-access
                if director is not None and director.current_path():
                    params = director.plan.params(bean_key(director.current_path()))
            except Exception as e: # pylint: disable=broad-except
                _log.debug(e)
            stages.update(three_stages(qmc.timex, qmc.temp1, qmc.temp2, qmc.timeindex, roast_args[5], fire_type(qmc.etypes), roast, params))
            log_row(folder, time.strftime('%Y-%m-%d', now), time.strftime('%H:%M', now), batch, str(qmc.title or ''),
                roast, background, name, stages)
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)

    def watch_roast_end(self) -> None:
        """Called periodically: on roast end save modified events to a new file and restore the loaded background."""
        qmc = self.aw.qmc
        start = bool(qmc.flagstart)
        try:
            if self._restore_due and (start or len(qmc.timex) < 10 or qmc.timeindex[0] < 0):
                self._restore_due = False
                if self._bg_key == (id(qmc.backgroundprofile), str(qmc.backgroundpath), len(qmc.backgroundEvents)):
                    # (only into the background they were taken from: another one may have been loaded meanwhile)
                    self._restore_originals(keep_executed=False)
                    self.redraw()
            if start and not self._was_start and self._paused_by_us:
                # a new roast starts: a manual takeover of the previous roast must not silently disable playback
                self.resume_playback()
            if self._was_start and not start:
                self.log_integrals()
                if self._paused_by_us:
                    self.resume_playback()
                pending, self.pending_save = self.pending_save, None
                if pending is not None or (qmc.timeindex[6] > 0 and self.any_modified()):
                    saved = self.save_modified_background(pending)
                    if saved is not None and self.backup is not None:
                        self.aw.sendmessage(f'已覆蓋 {os.path.basename(saved)}（這一鍋的曲線和設定點）；原本的內容備份在 {self.backup}')
                    elif saved is not None:
                        self.aw.sendmessage(('這一鍋的曲線和設定點已另存為背景曲線：' if self.saved_roast
                            else '設定點已另存為背景曲線（這一鍋沒有可存的曲線，用的是原本的背景曲線）：') + os.path.basename(saved))
                    else:
                        self.aw.sendmessage('修改過的設定點無法另存：找不到原本的背景曲線檔')
                # the table stays as edited while the roast is on screen, so 另存曲線 pressed now still saves it
                # (hold times included); the originals come back when the roast is cleared or the next one starts
                self._restore_due = self.any_modified()
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
        self._was_start = start


def status_chip_style(background:str, colour:str, size:int = 16) -> str:
    return (f'background: {background}; color: {colour}; border-radius: 12px; padding: 3px 14px;'
            f' font-size: {size}px; font-weight: 700; letter-spacing: 2px;')

def step_button(text:str, tip:str) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName('step')
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    return b


class CurrentRowFrame(QStyledItemDelegate):
    """Draws a frame around the row of the set point in force (its items carry True in the user role)."""

    def paint(self, painter:Any, option:Any, index:Any) -> None:
        super().paint(painter, option, index)
        if painter is None or not index.data(Qt.ItemDataRole.UserRole):
            return
        r = option.rect
        model = index.model()
        painter.save()
        painter.setClipRect(r)   # nothing outside the cell: no traces are left when the frame moves on
        painter.setPen(QPen(QColor(GREEN_EDGE), 2))
        painter.drawLine(r.left(), r.top() + 1, r.right(), r.top() + 1)
        painter.drawLine(r.left(), r.bottom() - 1, r.right(), r.bottom() - 1)
        if index.column() == 0:
            painter.drawLine(r.left() + 1, r.top(), r.left() + 1, r.bottom())
        if model is not None and index.column() == model.columnCount() - 1:
            painter.drawLine(r.right() - 1, r.top(), r.right() - 1, r.bottom())
        painter.restore()


class SetpointList(QWidget):
    """Requirement 3: the set points of the background curve, listed in the right hand panel.
    One row per set point with time, temperature and the value of each replayed event type.
    Tap a row: a slim row of − and + opens right below it, one pair under each value."""

    def __init__(self, aw:'ApplicationWindow', controller:PlaybackController) -> None:
        super().__init__()
        self.aw = aw
        self.c = controller
        self._groups:list[list[int]] = []
        self._types:list[int] = []
        self._with_hold:bool = False
        self._selected:int|None = None      # an event index of the selected set point
        self._editor_row:int = -1
        self._built:tuple[object, ...]|None = None
        self._first_pending:int = -1
        self._cells:dict[Any, QSpinBox] = {}   # number fields of the selected row: 'trigger', 'hold' or an event type

        self.title = QLabel('設定點')
        self.title.setObjectName('panelTitle')
        self.mode = QLabel('')
        self.mode.setStyleSheet('font-size: 13px; color: #3C4766;')
        head = QHBoxLayout()
        head.addWidget(self.title)
        head.addStretch(1)
        head.addWidget(self.mode)

        self.table = QTableWidget(0, 2)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setShowGrid(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideNone)
        self._current_pos:int = -1
        vh = self.table.verticalHeader()
        if vh is not None:
            vh.setVisible(False)
            vh.setDefaultSectionSize(40)
        hh = self.table.horizontalHeader()
        if hh is not None:
            hh.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            hh.setSectionsClickable(False)
            hh.setMinimumSectionSize(30)
            # time and temperature get the room they need (-00:06, 156.4°); the values share the rest
            for column, width in ((0, 68), (1, 72)):
                hh.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
                self.table.setColumnWidth(column, width)
        self.table.setStyleSheet('QTableWidget { border: 1px solid #BFC6CC; border-radius: 0; background: #FFFFFF;'
            f' font-family: {MONO_FONT}; font-size: 16px; font-weight: 600; }}'
            'QHeaderView::section { background: #EDEFEE; border: none; border-bottom: 1px solid #98A1AE; padding: 2px; min-height: 26px;'
            f' color: #3C4766; font-family: {HAN_FONT}; font-size: 14px; font-weight: 700; }}')
        self.table.cellClicked.connect(self._clicked)
        self._frame = CurrentRowFrame(self.table)
        self.table.setItemDelegate(self._frame)

        self.legend = QLabel('綠＝現在　灰＝已執行　藍＝改過')
        self.legend.setStyleSheet('font-size: 12px; color: #3C4766;')
        self.restore = QPushButton('全部還原')
        self.restore.clicked.connect(self._restore_all)
        foot = QHBoxLayout()
        self.legend.setVisible(False)   # the colours of the rows speak for themselves; kept as the tool tip of the list
        self.table.setToolTip(self.legend.text())
        self.save_as = QPushButton('另存曲線')
        self.save_as.setToolTip('把現在的設定點（修改、刪除、定時）存成一個新的背景曲線檔')
        self.save_as.clicked.connect(lambda _=False: self._save_as())
        self.insert = QPushButton('＋ 插入')
        self.insert.setToolTip('在選取的設定點後面插入一個新的設定點（沒選就加在最後）。\n先帶入當時的數值，再用下面的 − ＋ 調整時間／溫度和各項數值。')
        self.insert.clicked.connect(lambda _=False: self._insert())
        foot.setSpacing(6)
        foot.addWidget(self.insert, 1)
        foot.addWidget(self.save_as, 1)
        foot.addWidget(self.restore, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addLayout(head)
        layout.addWidget(self.table, 1)
        layout.addLayout(foot)

        self._redraw_timer = QTimer(self)
        self._redraw_timer.setSingleShot(True)
        self._redraw_timer.setInterval(600)
        self._redraw_timer.timeout.connect(self.c.redraw)

    # -- structure -------------------------------------------------------------

    def _selected_pos(self) -> int|None:
        if self._selected is not None:
            for pos, group in enumerate(self._groups):
                if self._selected in group:
                    return pos
        return None

    def _selected_group(self) -> list[int]:
        pos = self._selected_pos()
        return self._groups[pos] if pos is not None else []

    def _table_row(self, pos:int) -> int:
        return pos + 1 if 0 <= self._editor_row <= pos else pos

    def _clicked(self, row:int, _col:int) -> None:
        if row == self._editor_row:
            return
        pos = row - 1 if 0 <= self._editor_row < row else row
        if 0 <= pos < len(self._groups):
            group = self._groups[pos]
            self._selected = None if self._selected in group else group[0]  # a second tap closes the controls
            self.refresh()

    def _editor(self, group:list[int]) -> QWidget:
        """Controls of the selected set point: one slim row right below it, a − and a + under each of its values
        (keep one pressed to go on counting). Under the column that does not trigger: remove the set point."""
        qmc = self.aw.qmc
        box = QWidget()
        box.setObjectName('fugoSetpointEditor')
        box.setStyleSheet('QWidget#fugoSetpointEditor { background: ' + ROW_EDIT + '; border: 0; border-bottom: 1px solid #98A1AE; }'
            'QPushButton { min-width: 24px; max-width: 30px; min-height: 28px; max-height: 28px; padding: 0; font-size: 18px; }'
            'QPushButton#remove { max-width: 54px; font-size: 14px; }')
        row = QHBoxLayout(box)
        row.setContentsMargins(2, 2, 2, 4)
        row.setSpacing(0)

        def pair(name:str, step:int, unit:str, action:Any) -> QWidget:
            cell = QWidget()
            line = QHBoxLayout(cell)
            line.setContentsMargins(1, 0, 1, 0)
            line.setSpacing(3)
            for text, delta, word in (('−', -step, '減'), ('+', step, '加')):
                b = QPushButton(text)
                b.setToolTip(f'{name}{word} {step}{unit}')
                b.setAccessibleName(f'{name}{word} {step}{unit}')
                b.setAutoRepeat(True)
                b.setAutoRepeatDelay(400)
                b.setAutoRepeatInterval(90)
                b.clicked.connect(lambda _=False, d=delta: action(d))
                line.addWidget(b)
            return cell

        remove = QPushButton('刪除')
        remove.setObjectName('remove')
        remove.setProperty('kind', 'danger')
        remove.setToolTip('刪除這個設定點：它不再執行；按「全部還原」可以拿回來')
        remove.clicked.connect(lambda _=False: self._delete())
        by_temp = self.c.by_temperature()
        trigger = (pair('溫度', TEMP_STEP, ' 度', lambda d: self._move(d, True)) if by_temp
            else pair('時間', TIME_STEP, ' 秒', lambda d: self._move(d, False)))
        cells:list[QWidget] = [remove, trigger] if by_temp else [trigger, remove]
        for etype in self.c.editable_types():
            cells.append(pair(qmc.Betypesf(etype), 1, '', lambda d, t=etype: self._bump(t, d)))
        cells.append(pair('定時', HOLD_STEP, ' 秒', self._change_hold))
        for cell in cells:
            row.addWidget(cell, 1, Qt.AlignmentFlag.AlignCenter)
        return box

    def _bump(self, etype:int, delta:int) -> None:
        group = self._selected_group()
        if not group:
            return
        qmc = self.aw.qmc
        own = {qmc.backgroundEtypes[i]: i for i in group}
        value = self.c.event_value(own[etype]) if etype in own else self.c.carried_value(qmc.backgroundEvents[group[0]], etype)
        value = max(int(self.aw.eventslidermin[etype]), min(int(self.aw.eventslidermax[etype]), value + delta))
        self._set_type_value(etype, value)

    def _rebuild(self) -> None:
        qmc = self.aw.qmc
        self._types = self.c.editable_types()
        self._with_hold = True   # the hold column is always there: its − and + sit under it
        pos = self._selected_pos()
        group = self._groups[pos] if pos is not None else []
        if group and any(self.c.executed(i) for i in group):
            pos, group, self._selected = None, [], None   # done: nothing left to change
        self._editor_row = pos + 1 if pos is not None else -1
        scroll = self.table.verticalScrollBar()
        position = scroll.value() if scroll is not None else 0
        self.table.clearSpans()
        self.table.setRowCount(0) # drops all former items and the former controls
        self.table.setColumnCount(2 + len(self._types) + (1 if self._with_hold else 0))
        self.table.setHorizontalHeaderLabels(['時間', '溫度'] + [qmc.Betypesf(t) for t in self._types] + ['定時'])
        self.table.setRowCount(len(self._groups) + (1 if group else 0))
        for row in range(self.table.rowCount()):
            if row == self._editor_row:
                editor = self._editor(group)
                self.table.setSpan(row, 0, 1, self.table.columnCount())
                self.table.setCellWidget(row, 0, editor)
                self.table.setRowHeight(row, 42)
            else:
                self.table.setRowHeight(row, 40)
                for col in range(self.table.columnCount()):
                    item = QTableWidgetItem('')
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.table.setItem(row, col, item)
        self._cells = {}
        if group and self._editor_row > 0:
            self._number_fields(self._editor_row - 1, group)
        if scroll is not None:
            scroll.setValue(position)

    def _number_fields(self, row:int, group:list[int]) -> None:
        """The values of the selected row can be typed: tap a number, type, Enter."""
        style = (f'QAbstractSpinBox {{ font-family: {MONO_FONT}; font-size: 16px; font-weight: 600; color: {NAVY}; background: #FBFDFE;'
            ' border: 1px solid #BFC6CC; border-top: 2px solid #98A1AE; border-radius: 5px; padding: 0; margin: 3px 2px;'
            ' min-width: 0; min-height: 0; }')

        def field(key:Any, col:int, low:int, high:int, suffix:str, name:str, action:Any, decimals:int = 0) -> None:
            spin:Any = QDoubleSpinBox() if decimals else QSpinBox()
            if decimals:
                spin.setDecimals(decimals)
            spin.setRange(low, high)
            spin.setSuffix(suffix)
            spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
            spin.setKeyboardTracking(False)   # acts on Enter or on leaving the field, not on every key
            spin.setAccessibleName(name)
            spin.setToolTip(f'點一下直接輸入{name}，按 Enter 確定')
            spin.setStyleSheet(style + ('QAbstractSpinBox { font-size: 14px; margin: 3px 0px; }' if decimals else ''))
            spin.valueChanged.connect(action)
            self.table.setCellWidget(row, col, spin)
            self._cells[key] = spin

        if self.c.by_temperature():
            field('trigger', 1, 0, 300, '°', '溫度', self._type_temp, 1)
        for k, etype in enumerate(self._types):
            field(etype, 2 + k, int(self.aw.eventslidermin[etype]), int(self.aw.eventslidermax[etype]), '',
                self.aw.qmc.Betypesf(etype), lambda v, t=etype: self._set_type_value(t, v))
        field('hold', 2 + len(self._types), 0, HOLD_MAX, ' 秒', '定時（秒）', self._type_hold)

    def _type_temp(self, value:float) -> None:
        group = self._selected_group()
        temp = self.c.event_temp(group[0]) if group else None
        if temp is not None and abs(round(temp, 1) - value) >= 0.05:
            self.c.move_group(group, value - temp, True, target=round(float(value), 1))
            self._redraw_timer.start()
            self.refresh()

    def _type_hold(self, value:int) -> None:
        group = self._selected_group()
        if group and self.c.hold_seconds(group) != value:
            self._change_hold(value - self.c.hold_seconds(group))

    @staticmethod
    def _show_number(spin:Any, value:float) -> None:
        if not spin.hasFocus() and abs(spin.value() - value) > 1e-6:
            spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(False)

    # -- actions -----------------------------------------------------------------

    def _move(self, delta:float, by_temp:bool) -> None:
        self.c.move_group(self._selected_group(), delta, by_temp)
        self._redraw_timer.start()
        self.refresh()

    def _set_type_value(self, etype:int, value:int) -> None:
        group = self._selected_group()
        if not group or any(self.c.executed(i) for i in group):
            return
        qmc = self.aw.qmc
        sample = qmc.backgroundEvents[group[0]]
        own = {qmc.backgroundEtypes[i]: i for i in group}
        i = self.c.ensure_event(sample, etype)   # may add the event, which renumbers the events
        self._selected = i
        self._groups = []                        # indices changed: build the list anew
        self._built = None
        self.c.set_event_value(i, value)
        self._redraw_timer.start()
        self.refresh()

    def _delete(self) -> None:
        self.c.delete_group(self._selected_group())
        self._selected = None
        self._groups = []
        self._built = None
        self._redraw_timer.start()
        self.refresh()

    def _insert(self) -> None:
        group = self.c.insert_group(self._selected_group() or None)
        if not group:
            QMessageBox.information(self, '插入設定點', '這裡插不進去：和下一個設定點之間沒有空位，或已經超過曲線的結尾。\n'
                '請選另一個設定點再插入，或先把下一個設定點往後移。')
            return
        self._selected = group[0]
        self._groups = []
        self._built = None
        self._redraw_timer.start()
        self.refresh()

    def _save_as(self) -> None:
        """Saves the set points as they are now (changes, deletions, hold times) as a background curve of its own."""
        suggestion = self.c.modified_background_path()
        if suggestion is None:
            QMessageBox.information(self, '另存曲線', '找不到目前的背景曲線檔，無法另存。')
            return
        original = str(self.aw.qmc.backgroundpath)
        box = QMessageBox(self)
        box.setWindowTitle('另存曲線')
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(f'要怎麼存？\n\n覆蓋原檔：{os.path.basename(original)}\n'
            '　排程裡後面用這個檔的每一鍋，都會照新的版本烘。\n　原本的內容會先留一份備份。\n\n'
            f'另存新檔：{os.path.basename(suggestion)}\n　原檔不動，新版本是另一個檔。')
        over = box.addButton('覆蓋原檔', QMessageBox.ButtonRole.DestructiveRole)
        new = box.addButton('另存新檔', QMessageBox.ButtonRole.AcceptRole)
        box.addButton('取消', QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(new)
        box.exec()
        overwrite = box.clickedButton() is over
        if overwrite:
            target = original
        elif box.clickedButton() is new:
            target, _filter = QFileDialog.getSaveFileName(self, '另存曲線', suggestion, 'Artisan (*.alog)')
            if not target:
                return
            if not target.lower().endswith('.alog'):
                target += '.alog'
            if os.path.abspath(target) == os.path.abspath(original):
                QMessageBox.information(self, '另存曲線', '這是原本的曲線檔。要覆蓋它請再按一次「另存曲線」，選「覆蓋原檔」。')
                return
        else:
            return
        if self.aw.qmc.flagstart:   # the curve of this roast is complete only when it is over
            self.c.pending_save = target
            QMessageBox.information(self, '另存曲線', '這一鍋還在烘，曲線要等結束才完整。\n'
                + (f'已經記下來：結束記錄後會覆蓋原檔\n{os.path.basename(target)}\n（原本的內容會先備份）\n' if overwrite
                    else f'已經記下來：結束記錄後會自動存成\n{os.path.basename(target)}\n') +
                '內容是這一鍋的溫度曲線，加上到時候設定點表的內容。')
            self.refresh()
            return
        saved = self.c.save_modified_background(target)
        if saved is None:
            QMessageBox.warning(self, '另存曲線', '另存失敗。')
            return
        if self.c.backup is not None:
            self.aw.sendmessage(f'已覆蓋 {os.path.basename(saved)}；原本的內容備份在 {self.c.backup}')
        if self.c.saved_roast:
            if self.c.backup is None:
                self.aw.sendmessage(f'這一鍋的曲線和設定點已另存為背景曲線：{os.path.basename(saved)}')
        else:
            self.aw.sendmessage(f'設定點已另存為背景曲線：{os.path.basename(saved)}')
            QMessageBox.information(self, '另存曲線', '目前沒有烘好的一鍋可以存，\n所以存的是原本的背景曲線加上設定點表。\n\n'
                '要存當次的曲線：烘完、還沒按 RESET 或「準備下一鍋」之前按「另存曲線」，\n或在烘焙中先按，結束時會自動存。')
        if not self.aw.qmc.flagstart:
            self.aw.loadbackgroundRedraw(saved, False, True)   # go on with the saved curve
        self.refresh()

    def _change_hold(self, delta:int) -> None:
        group = self._selected_group()
        if group:
            group = self.c.set_hold(group, self.c.hold_seconds(group) + delta)
            self._selected = group[0] if group else None
            self._groups = []
            self._built = None
            self._redraw_timer.start()
            self.refresh()

    def _restore_all(self) -> None:
        self.c.restore_all()
        self._selected = None
        self._groups = []
        self._built = None
        self._redraw_timer.start()
        self.refresh()

    # -- display -------------------------------------------------------------------

    def refresh(self) -> None:
        try:
            qmc = self.aw.qmc
            self.c.sync_background()
            groups = self.c.groups()
            if groups != self._groups and self._groups and self._selected is not None and \
                    not any(self._selected in g for g in groups):
                self._selected = None
            selected = self._selected_group() if groups == self._groups else []
            selected_done = bool(selected) and any(self.c.executed(i) for i in selected)
            built = (tuple(tuple(g) for g in groups), self._selected, self.c.by_temperature(), selected_done,
                tuple(qmc.Betypesf(t) for t in range(4)), any(self.c.hold_seconds(g) > 0 for g in groups))
            if built != self._built:
                self._groups = groups
                self._rebuild()
                self._built = (built[0], self._selected, built[2], False, built[4], built[5])
            self.mode.setText(f'回放依據：{self.c.replay_mode()}')
            self.restore.setEnabled(self.c.any_modified())
            last:dict[int, int] = {}
            first_pending = -1
            selected_pos = self._selected_pos()
            # the set point in force: the last one executed of the roast being recorded
            current_pos = -1
            if qmc.flagstart:
                for pos, group in enumerate(self._groups):
                    if all(self.c.executed(i) for i in group):
                        current_pos = pos
            if current_pos != self._current_pos:
                self._current_pos = current_pos
                viewport = self.table.viewport()
                if viewport is not None:
                    viewport.update()   # the frame moved: paint the whole list anew
            for pos, group in enumerate(self._groups):
                row = self._table_row(pos)
                done = all(self.c.executed(i) for i in group)
                changed = any(self.c.modified(i) for i in group)
                if not done and first_pending < 0:
                    first_pending = pos
                temp = self.c.event_temp(group[0])
                own = {qmc.backgroundEtypes[i]: self.c.event_value(i) for i in group}
                last.update(own)
                texts = [format_time(self.c.event_time(group[0])), '--' if temp is None else f'{temp:.1f}°']
                texts += [str(last[t]) if t in last else '–' for t in self._types]
                hold = self.c.hold_seconds(group)
                if self._with_hold:
                    texts.append(format_time(hold) if hold else '')
                is_selected = pos == selected_pos
                if is_selected and self._cells:
                    if 'trigger' in self._cells and temp is not None:
                        self._show_number(self._cells['trigger'], round(temp, 1))
                    for t in self._types:
                        if t in self._cells and t in last:
                            self._show_number(self._cells[t], int(last[t]))
                    if 'hold' in self._cells:
                        self._show_number(self._cells['hold'], int(self.c.hold_seconds(group)))
                for col, text in enumerate(texts):
                    item = self.table.item(row, col)
                    if item is None:
                        continue
                    is_current = pos == current_pos
                    item.setText(text)   # the row in force is the green one
                    item.setData(Qt.ItemDataRole.UserRole, is_current)
                    is_own = col < 2 or col - 2 >= len(self._types) or self._types[col - 2] in own
                    if is_selected:
                        item.setForeground(QColor(NAVY))
                        item.setBackground(QColor(ROW_EDIT))
                    else:
                        item.setForeground(QColor('#FFFFFF' if is_current else (ROW_DONE_TEXT if (done or not is_own) else NAVY)))
                        item.setBackground(QColor(GREEN if is_current else (ROW_DONE if done else (ROW_CHANGED if changed else '#FFFFFF'))))
            if first_pending != self._first_pending:
                self._first_pending = first_pending
                if first_pending >= 0 and selected_pos is None:
                    # keep the set point in force in view, one finished row above it
                    item = self.table.item(self._table_row(max(0, (current_pos if current_pos >= 0 else first_pending) - 1)), 0)
                    if item is not None:
                        self.table.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtTop)
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)


def k_args(qmc:Any) -> tuple[tuple[Any, ...], tuple[Any, ...]|None]:
    """What fugo_kvalue.k_value() needs of the roast in memory and of the background (None without one)."""
    roast = (qmc.timex, qmc.temp1, qmc.temp2, int(qmc.timeindex[0]), int(qmc.timeindex[6]),
        list(zip([int(i) for i in qmc.specialevents], [int(t) for t in qmc.specialeventstype],
            [float(v) for v in qmc.specialeventsvalue], strict=False)))
    background = None
    if qmc.backgroundprofile is not None and len(qmc.timeB) > 0:
        background = (qmc.timeB, qmc.temp1B, qmc.temp2B, int(qmc.timeindexB[0]), int(qmc.timeindexB[6]),
            list(zip([int(i) for i in qmc.backgroundEvents], [int(t) for t in qmc.backgroundEtypes],
                [float(v) for v in qmc.backgroundEvalues], strict=False)))
    return roast, background

def k_values(qmc:Any) -> tuple[dict[str, Any]|None, dict[str, Any]|None]:
    """For the panel: the values of the roast in memory and of the background, over the same stretch."""
    return k_pair(*k_args(qmc))


def hide_plus_icon(aw:'ApplicationWindow') -> None:
    """The account icon at the left of Artisan's top row (its artisan.plus service) is not used here: hidden.
    The service itself is untouched; it stays reachable in Artisan's menu."""
    try:
        actions = aw.ntb.actions()
        if actions and actions[0].isVisible():   # Artisan keeps this action first in its tool bar
            actions[0].setVisible(False)
    except Exception as e: # pylint: disable=broad-except
        _log.exception(e)


def move_readouts_above_chart(aw:'ApplicationWindow') -> None:
    """Moves Artisan's temperature readouts (ET, BT, deltas, ...) from the right of the chart into Artisan's top
    row, right of the timer: tool bar, phases, buttons, timer and temperatures form one line.
    The readout widgets themselves stay Artisan's own; only their container is re-placed."""
    try:
        frame = aw.lcdFrame
        box = frame.layout()
        if isinstance(box, QBoxLayout):
            aw.midlayout.removeWidget(frame)
            box.setDirection(QBoxLayout.Direction.LeftToRight)
            box.setSpacing(8)
            box.setContentsMargins(0, 0, 0, 0)
            for k in range(box.count()):
                entry = box.itemAt(k)
                if entry is not None and entry.widget() is not None:
                    box.setAlignment(entry.widget(), Qt.AlignmentFlag.AlignVCenter)
            last = box.itemAt(box.count() - 1)
            if last is not None and last.spacerItem() is not None:
                box.removeItem(last)   # the stretch that kept the readouts at the top of their former column
            frame.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum)
            frame.setContentsMargins(0, 0, 0, 0)
            top = aw.level1layout
            for k in range(top.count()):   # the wide gap Artisan leaves before its buttons makes room
                entry = top.itemAt(k)
                spacer = entry.spacerItem() if entry is not None else None
                if spacer is not None and spacer.sizeHint().width() >= 50 and not spacer.expandingDirections():
                    spacer.changeSize(12, 0, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)
            top.addSpacing(12)
            top.addWidget(frame)
            top.invalidate()
    except Exception as e: # pylint: disable=broad-except
        _log.exception(e)


class PlaybackPanel(QDockWidget):
    """Requirement 2: state display, takeover/resume button and manual value entry (+, -, typed number)."""

    def __init__(self, aw:'ApplicationWindow') -> None:
        super().__init__('回放控制', aw)
        self.aw = aw
        self.c = PlaybackController(aw)
        self.setpoints = SetpointList(aw, self.c)
        self._slider_signature:tuple[tuple[int, str, int, int], ...]|None = None
        self.suppress_setpoints:bool = False   # the bean parameters (fugo_schedule.py) are open in their place
        self._spins:dict[int, QSpinBox] = {}
        self.setObjectName('fugoPlaybackPanel')
        self.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        self.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable | QDockWidget.DockWidgetFeature.DockWidgetFloatable)

        body = QWidget()
        # the top of the panel is kept compact: the room goes to the list of set points below
        # the look comes from the designed sheet (fugo_brand/fugo_theme.qss), applied to this panel only
        body.setStyleSheet(panel_sheet() + 'QWidget#fugoPanelBody { background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #FCFCFA,stop:1 #F3F5F3); }')
        body.setObjectName('fugoPanelBody')
        self.setTitleBarWidget(QWidget())   # no title bar: the panel has its own title and cannot be dragged loose by accident
        title = QLabel('回放控制')
        title.setObjectName('panelTitle')
        self.status = QLabel('')
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status.setProperty('role', 'well')
        self.status.setFixedHeight(36)
        self.toggle = QPushButton('')
        self.toggle.setProperty('kind', 'cyan')
        self.toggle.setProperty('edge', 'l')
        self.toggle.setStyleSheet('font-size: 22px; min-height: 46px;')
        self.toggle.clicked.connect(self._toggle)
        self.hint = QLabel('')
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet('font-size: 13px; color: #3C4766;')
        self.by_temp = QPushButton('改成依豆溫回放')
        self.by_temp.clicked.connect(self._replay_by_bt)
        self.names = QLabel('')
        self.names.setWordWrap(True)
        self.names.setStyleSheet('font-size: 13px; color: #A3192A;')
        self.align = QPushButton('對齊名稱，讓它回放')
        self.align.clicked.connect(self._align_names)
        self.sliders_box = QWidget()
        self.sliders_layout = QGridLayout(self.sliders_box)
        self.sliders_layout.setContentsMargins(0, 0, 0, 0)
        self.sliders_layout.setHorizontalSpacing(8)
        self.sliders_layout.setVerticalSpacing(6)

        layout = QVBoxLayout(body)
        layout.setContentsMargins(11, 8, 11, 8)
        layout.setSpacing(6)
        self.bg_name = QLabel('')   # which curve file is the background right now
        self.bg_name.setWordWrap(False)
        self.bg_name.setStyleSheet('font-size: 14px; font-weight: 700; color: #14658A;')
        layout.addWidget(title)
        layout.addWidget(self.bg_name)
        self.k_line = QLabel('')   # K value of the stretch with fixed fire and air after the turning point
        self.k_line.setStyleSheet(f'font-family: {MONO_FONT}; font-size: 14px; font-weight: 600; color: {NAVY};'
            ' background: #EEF1F4; border: 1px solid #BFC6CC; border-radius: 4px; padding: 3px 6px;')
        self.k_line.setToolTip('回溫點後 45 秒起，到火力／風量第一次改變為止（最長 5 分鐘）這一段：\n'
            '豆溫積分 = 豆溫對時間的積分；風溫積分 = 出風溫對時間的積分。單位是「度 × 分鐘」，兩個分開算。\n'
            '括號是和背景曲線同一段時間相比的差。\n'
            '每一鍋結束時會記到烘焙紀錄資料夾的 FUGO_積分紀錄.csv（可用 Excel 開）。')
        self.k_line.setVisible(False)
        self._k_key:Any = None
        layout.addWidget(self.k_line)
        layout.addWidget(self.status)
        layout.addWidget(self.toggle)
        layout.addWidget(self.hint)
        layout.addWidget(self.by_temp)
        layout.addWidget(self.names)
        layout.addWidget(self.align)
        layout.addWidget(self.sliders_box)
        layout.addWidget(self.setpoints, 1)
        layout.addStretch(0) # takes the room while there are no set points to list
        self.body_layout = layout
        self.setpoints.setMinimumHeight(190)   # below that the panel scrolls rather than squeezing the list
        # everything is inside a scroll area: on a low screen, or with the parameters open, nothing is cut off
        area = QScrollArea()
        area.setObjectName('fugoPanelScroll')
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setStyleSheet('QScrollArea#fugoPanelScroll { background: #F7F8F6; border: 0; }'
            'QScrollBar:vertical { width: 10px; background: transparent; margin: 0; }'
            'QScrollBar::handle:vertical { background: #98A1AE; border-radius: 5px; min-height: 40px; }'
            'QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }')
        body.setFixedWidth(334)   # as designed, with or without the scroll bar beside it
        area.setWidget(body)
        area.setFixedWidth(346)   # the designed 334 and room for the scroll bar; the room beyond goes to the chart
        self.scroll_area = area
        self.setWidget(area)
        self._corners = corner_frame(area)

        # a slider moved by hand is a manual takeover; these Qt signals only fire on user interaction,
        # not when playback moves a slider via aw.moveslider()
        for slider in (aw.slider1, aw.slider2, aw.slider3, aw.slider4):
            slider.sliderReleased.connect(self.c.user_moved_slider)
            slider.actionTriggered.connect(lambda _action=0: self.c.user_moved_slider())

        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_MS)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()

    def _toggle(self) -> None:
        self.c.toggle()
        self.refresh()

    def _replay_by_bt(self) -> None:
        # same setting as Artisan's background dialog: replay events by BT
        self.aw.qmc.replayType = 1
        self.aw.sendmessage('回放依據已改成豆溫（回溫點之前仍依時間）')
        self.refresh()

    def _align_names(self) -> None:
        self.c.align_names()
        self.c.redraw()
        self.refresh()

    def _rebuild_sliders(self, signature:tuple[tuple[int, str, int, int], ...]) -> None:
        while self.sliders_layout.count():
            item = self.sliders_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        self._spins = {}
        for row, (n, name, vmin, vmax) in enumerate(signature):
            label = QLabel(name)
            label.setStyleSheet('font-size: 20px; font-weight: 700;')
            minus = step_button('−', f'{name}減 {VALUE_STEP}')
            plus = step_button('+', f'{name}加 {VALUE_STEP}')
            spin = QSpinBox()
            spin.setRange(vmin, vmax)
            spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
            spin.setKeyboardTracking(False) # a typed number is applied on Enter or when leaving the field
            spin.setAccessibleName(name)
            spin.setValue(int(self.aw.eventslidervalues[n]))
            spin.valueChanged.connect(lambda v, n=n: self._apply(n, v))
            minus.clicked.connect(lambda _=False, s=spin: s.setValue(s.value() - VALUE_STEP))
            plus.clicked.connect(lambda _=False, s=spin: s.setValue(s.value() + VALUE_STEP))
            self.sliders_layout.addWidget(label, row, 0)
            self.sliders_layout.addWidget(minus, row, 1)
            self.sliders_layout.addWidget(spin, row, 2)
            self.sliders_layout.addWidget(plus, row, 3)
            self._spins[n] = spin
        self.sliders_layout.setColumnStretch(0, 1)

    def _apply(self, n:int, value:int) -> None:
        if value != int(self.aw.eventslidervalues[n]):
            self.c.set_slider(n, value)
            self.refresh()

    def _refresh_k(self) -> None:
        qmc = self.aw.qmc
        key = (len(qmc.timex), len(qmc.specialevents), int(qmc.timeindex[0]), int(qmc.timeindex[6]),
            id(qmc.backgroundprofile), len(qmc.backgroundEvents))
        if key == self._k_key:
            return
        self._k_key = key
        try:
            text = k_text(*k_values(qmc))
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
            text = ''
        self.k_line.setText(text)
        self.k_line.setVisible(bool(text))

    def refresh(self) -> None:
        try:
            aw = self.aw
            self.c.watch_roast_end()
            self.c.watch_hold()
            self.c.sync_background()
            signature = tuple((n, aw.qmc.etypesf(n), int(aw.eventslidermin[n]), int(aw.eventslidermax[n]))
                    for n in range(4) if aw.eventslidervisibilities[n])   # all of them, the drum included
            if aw.sliderDock.isVisible():
                aw.sliderDock.setVisible(False)   # Artisan's own sliders on the left are replaced by the rows here
            hide_plus_icon(aw)
            if aw.EventsGroupLayout.isVisible() or any(aw.minieventsflags):
                # Artisan's event editor row below the chart is not used: events are set in the list of set points
                aw.minieventsflags = [0, 0, 0]
                aw.EventsGroupLayout.setVisible(False)
            if signature != self._slider_signature:
                self._slider_signature = signature
                self._rebuild_sliders(signature)
            for n, spin in self._spins.items():
                v = int(aw.eventslidervalues[n])
                if not spin.hasFocus() and spin.value() != v:
                    spin.blockSignals(True)
                    spin.setValue(v)
                    spin.blockSignals(False)
            path = str(aw.qmc.backgroundpath or '') if aw.qmc.backgroundprofile is not None else ''
            if path:
                stem = os.path.splitext(os.path.basename(path))[0]
                roast, differs = curve_origin(aw.qmc.backgroundprofile, stem)
                metrics = self.bg_name.fontMetrics()   # one line each: a long bean name is shortened in the middle
                room = max(120, self.bg_name.width() - 4)
                self.bg_name.setText(metrics.elidedText(f'背景：{stem}', Qt.TextElideMode.ElideMiddle, room)
                    + (f'\n{metrics.elidedText(roast, Qt.TextElideMode.ElideRight, room)}' if roast else ''))
                self.bg_name.setToolTip(path)
                self.bg_name.setStyleSheet('font-size: 14px; font-weight: 700; color: ' + ('#A3192A;' if differs else '#14658A;'))
            else:
                self.bg_name.setText('背景：沒有載入')
                self.bg_name.setToolTip('')
                self.bg_name.setStyleSheet('font-size: 14px; font-weight: 700; color: #A3192A;')
            self._refresh_k()
            has_bg = self.c.has_background_events()
            self.by_temp.setVisible(has_bg and aw.qmc.replayType == 0)
            self.setpoints.setVisible(has_bg and not self.suppress_setpoints)
            if has_bg:
                self.setpoints.refresh()
            wrong = self.c.mismatched_types() if has_bg else []
            self.names.setVisible(bool(wrong))
            self.align.setVisible(bool(wrong))
            if wrong:
                self.names.setText('注意：' + '、'.join(f'背景曲線叫「{aw.qmc.Betypesf(t)}」，現在的設定叫「{aw.qmc.etypesf(t)}」' for t in wrong)
                    + '。名稱不同，Artisan 不會回放這一項。')
            mode = f'回放依據：{self.c.replay_mode()}。'
            if not has_bg:
                self.status.setText('無背景事件')
                set_props(self.status, state='idle')
                self.toggle.setText('手動接手')
                self.toggle.setEnabled(False)
                self.hint.setText('載入含火力、風力事件的背景曲線後才能回放。')
            elif self.c.holding():
                self.status.setText(f'● 定時中 {format_time(self.c.hold_left())}')
                set_props(self.status, state='timer')
                self.toggle.setText('手動接手')
                self.toggle.setEnabled(True)
                self.hint.setText('這段時間固定用這組數值，不看溫度。時間一到就直接執行下一個設定點，不管溫度到了沒。')
            elif self.c.is_playing():
                self.status.setText('● 回放中')
                set_props(self.status, state='play')
                self.toggle.setText('手動接手')
                self.toggle.setEnabled(True)
                self.hint.setText(mode + '依背景曲線自動送出事件。' if self.c.playback_configured()
                    else '注意：「設定 → 事件 → 回放」裡沒有勾選任何要回放的事件類型。')
            else:
                self.status.setText('● 手動中')
                set_props(self.status, state='manual')
                self.toggle.setText('接回曲線')
                self.toggle.setEnabled(True)
                self.hint.setText(mode + '回放已暫停，由你調整。接回時會立刻調回曲線當下的數值，再繼續回放。')
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)


_panel:PlaybackPanel|None = None # module level reference keeps the panel alive

def install_playback_panel(aw:'ApplicationWindow') -> PlaybackPanel:
    global _panel # pylint: disable=global-statement
    _panel = PlaybackPanel(aw)
    aw.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, _panel)
    move_readouts_above_chart(aw)
    # the roast schedule, bean parameters and the end-of-roast strip
    from artisanlib.fugo_schedule import install_schedule # pylint: disable=import-outside-toplevel
    install_schedule(aw, _panel)
    return _panel
