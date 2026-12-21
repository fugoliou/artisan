#
# ABOUT
# FUGO CAFFE modification of Artisan (Coffed 5kg):
#   requirement 2  pause background event playback (manual takeover) and resume it
#   requirement 3  edit the not yet executed background playback events while roasting (strip above the chart)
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
import os
import uuid
from collections.abc import Sequence
from typing import Final, TYPE_CHECKING

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QAbstractItemView, QDockWidget, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from artisanlib.util import deserialize, serialize, encodeLocalStrict

if TYPE_CHECKING:
    from artisanlib.main import ApplicationWindow # pylint: disable=unused-import

_log: Final[logging.Logger] = logging.getLogger(__name__)

REFRESH_MS: Final[int] = 300
VALUE_STEP: Final[int] = 5   # +/- buttons change a value by this much
TIME_STEP: Final[int] = 5    # +/- buttons move an event by this many seconds
TEMP_STEP: Final[int] = 1    # +/- buttons move an event by this many degrees of the background temperature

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
        if qmc.backgroundPlaybackEvents:
            qmc.turn_playback_event_OFF()
            self._paused_by_us = True
            self.aw.updatePlaybackIndicatorSignal.emit()
            self.aw.sendmessage('手動接手：背景曲線回放已暫停')

    def resume_playback(self) -> None:
        qmc = self.aw.qmc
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
            self.aw.sendmessage(f'接回曲線：依{self.replay_mode()}從下一個還沒執行的事件起繼續回放')

    def toggle(self) -> None:
        if self.aw.qmc.backgroundPlaybackEvents:
            self.enter_manual()
        else:
            self.resume_playback()

    def user_moved_slider(self) -> None:
        """The operator moved a slider by hand: while roasting with playback on this is a manual takeover."""
        if self.roasting() and self.is_playing():
            self.enter_manual()

    def set_slider(self, n:int, value:int) -> None:
        """Send a manual value through Artisan's own slider path (records the event and fires the slider action)."""
        self.user_moved_slider()
        aw = self.aw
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
            return True
        return False

    def event_rows(self) -> list[int]:
        """Indices of the background events listed for editing: those of the event types set up for playback."""
        qmc = self.aw.qmc
        flags = qmc.specialeventplayback if self.playback_configured() else [True]*4
        n = min(len(qmc.backgroundEvents), len(qmc.backgroundEtypes), len(qmc.backgroundEvalues))
        return [i for i in range(n) if 0 <= qmc.backgroundEtypes[i] < 4 and flags[qmc.backgroundEtypes[i]]
                    and 0 <= qmc.backgroundEvents[i] < len(qmc.timeB)]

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
            (qmc.backgroundEvents[i] != self.orig_events[i] or abs(qmc.backgroundEvalues[i] - self.orig_values[i]) > 1e-9))

    def any_modified(self) -> bool:
        return any(self.modified(i) for i in range(min(len(self.orig_events), len(self.aw.qmc.backgroundEvents))))

    def original_text(self, i:int) -> str:
        qmc = self.aw.qmc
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

    def move_group(self, group:Sequence[int], delta:float, by_temp:bool = False) -> None:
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
            target = float(series[idx]) + delta
            new_idx = idx
            if delta > 0:
                new_idx = upper
                for j in range(idx + 1, min(upper, len(series) - 1) + 1):
                    if float(series[j]) >= target:
                        new_idx = j
                        break
            elif delta < 0:
                new_idx = lower
                for j in range(min(idx - 1, len(series) - 1), lower - 1, -1):
                    if float(series[j]) <= target:
                        new_idx = j
                        break
            new_idx = max(lower, min(upper, new_idx))
        else:
            new_idx = move_event_index([float(t) for t in qmc.timeB], idx, delta, lower, upper)
        for i in group:
            qmc.backgroundEvents[i] = new_idx

    def move_event(self, i:int, delta_seconds:float) -> None:
        self.move_group([i], delta_seconds)

    def restore_all(self) -> None:
        qmc = self.aw.qmc
        for i in range(min(len(self.orig_events), len(qmc.backgroundEvents))):
            if not self.executed(i) or not qmc.flagstart:
                qmc.backgroundEvents[i] = self.orig_events[i]
                qmc.backgroundEvalues[i] = self.orig_values[i]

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
        candidate = os.path.join(folder, f'{stem}_{batch}{ext or ".alog"}')
        n = 2
        while os.path.exists(candidate):
            candidate = os.path.join(folder, f'{stem}_{batch}_{n}{ext or ".alog"}')
            n += 1
        return candidate

    def save_modified_background(self) -> str|None:
        """Writes a copy of the background profile holding the modified events. The original file is never touched."""
        qmc = self.aw.qmc
        target = self.modified_background_path()
        if target is None:
            return None
        profile = deserialize(str(qmc.backgroundpath))
        if not profile:
            return None
        profile['specialevents'] = [int(e) for e in qmc.backgroundEvents]
        profile['specialeventstype'] = [int(t) for t in qmc.backgroundEtypes]
        profile['specialeventsvalue'] = [float(v) for v in qmc.backgroundEvalues]
        profile['specialeventsStrings'] = [encodeLocalStrict(s) for s in qmc.backgroundEStrings]
        profile['roastUUID'] = uuid.uuid4().hex # a profile of its own
        serialize(target, profile)
        return target

    def watch_roast_end(self) -> None:
        """Called periodically: on roast end save modified events to a new file and restore the loaded background."""
        qmc = self.aw.qmc
        start = bool(qmc.flagstart)
        try:
            if start and not self._was_start and self._paused_by_us:
                # a new roast starts: a manual takeover of the previous roast must not silently disable playback
                self.resume_playback()
            if self._was_start and not start:
                if self._paused_by_us:
                    self.resume_playback()
                if qmc.timeindex[6] > 0 and self.any_modified():
                    saved = self.save_modified_background()
                    if saved is not None:
                        self.aw.sendmessage(f'修改過的設定點已另存為背景曲線：{os.path.basename(saved)}')
                    else:
                        self.aw.sendmessage('修改過的設定點無法另存：找不到原本的背景曲線檔')
                    for i in range(min(len(self.orig_events), len(qmc.backgroundEvents))):
                        qmc.backgroundEvents[i] = self.orig_events[i]
                        qmc.backgroundEvalues[i] = self.orig_values[i]
                    self.redraw()
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
        self._was_start = start


def status_chip_style(background:str, colour:str, size:int = 16) -> str:
    return (f'background: {background}; color: {colour}; border-radius: 14px; padding: 5px 14px;'
            f' font-size: {size}px; font-weight: 700; letter-spacing: 2px;')

def step_button(text:str, tip:str) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName('step')
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    return b


class SetpointStrip(QDockWidget):
    """Requirement 3: the set points of the background curve, shown above the chart.
    One column per set point with time, temperature and the value of each replayed event type.
    Tap a column to change it with the controls on the right."""

    def __init__(self, aw:'ApplicationWindow', controller:PlaybackController) -> None:
        super().__init__('設定點', aw)
        self.aw = aw
        self.c = controller
        self._groups:list[list[int]] = []
        self._types:list[int] = []
        self._selected:int|None = None      # an event index of the selected set point
        self._first_pending:int = -1
        self.setObjectName('fugoSetpointStrip')
        self.setAllowedAreas(Qt.DockWidgetArea.TopDockWidgetArea | Qt.DockWidgetArea.BottomDockWidgetArea)
        self.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable | QDockWidget.DockWidgetFeature.DockWidgetFloatable)

        body = QWidget()
        body.setObjectName('fugoStripBody')
        body.setStyleSheet(PANEL_STYLE + 'QWidget#fugoStripBody { background: #FFFFFF; }'
            'QPushButton#step { min-width: 34px; max-width: 34px; min-height: 30px; font-size: 18px; }'
            'QSpinBox { font-size: 18px; min-height: 24px; min-width: 52px; max-width: 64px; padding: 2px; }')

        self.table = QTableWidget(2, 0)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectColumns)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setShowGrid(True)
        hh = self.table.horizontalHeader()
        if hh is not None:
            hh.setVisible(False)
            hh.setDefaultSectionSize(66)
            hh.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        vh = self.table.verticalHeader()
        if vh is not None:
            vh.setDefaultSectionSize(26)
            vh.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.table.setStyleSheet(f'QTableWidget {{ border: 1px solid rgba(32,39,94,0.14); border-radius: 8px; background: #FFFFFF;'
            f' gridline-color: rgba(32,39,94,0.10); font-family: {MONO_FONT}; font-size: 15px; font-weight: 600;'
            f' selection-background-color: {NAVY}; selection-color: #FFFFFF; }}'
            f'QHeaderView::section {{ background: {PAPER}; border: none; padding: 0 8px; color: {INK_MUTED};'
            f' font-family: {HAN_FONT}; font-size: 13px; }}')
        self.table.itemSelectionChanged.connect(self._selection_changed)

        # editor of the selected set point
        self.mode = QLabel('')
        self.mode.setStyleSheet(f'font-size: 12px; color: {INK_MUTED};')
        self.temp_label = QLabel('--')
        self.time_label = QLabel('--:--')
        for lab in (self.temp_label, self.time_label):
            lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lab.setMinimumWidth(64)
            lab.setStyleSheet(f'font-family: {MONO_FONT}; font-size: 18px; font-weight: 600; color: {NAVY};')
        self.temp_minus = step_button('−', f'觸發溫度減 {TEMP_STEP} 度')
        self.temp_plus = step_button('+', f'觸發溫度加 {TEMP_STEP} 度')
        self.time_minus = step_button('−', f'提早 {TIME_STEP} 秒')
        self.time_plus = step_button('+', f'延後 {TIME_STEP} 秒')
        self.temp_minus.clicked.connect(lambda _=False: self._move(-TEMP_STEP, True))
        self.temp_plus.clicked.connect(lambda _=False: self._move(TEMP_STEP, True))
        self.time_minus.clicked.connect(lambda _=False: self._move(-TIME_STEP, False))
        self.time_plus.clicked.connect(lambda _=False: self._move(TIME_STEP, False))
        self.restore = QPushButton('全部還原')
        self.restore.clicked.connect(self._restore_all)
        self.editor = QGridLayout()
        self.editor.setHorizontalSpacing(4)
        self.editor.setVerticalSpacing(4)
        self.editor.addWidget(QLabel('溫度'), 0, 0)
        self.editor.addWidget(self.temp_minus, 0, 1)
        self.editor.addWidget(self.temp_label, 0, 2)
        self.editor.addWidget(self.temp_plus, 0, 3)
        self.editor.addWidget(QLabel('時間'), 1, 0)
        self.editor.addWidget(self.time_minus, 1, 1)
        self.editor.addWidget(self.time_label, 1, 2)
        self.editor.addWidget(self.time_plus, 1, 3)
        self.editor.setColumnMinimumWidth(4, 12)
        self._value_widgets:dict[int, tuple[QLabel, QPushButton, QSpinBox, QPushButton]] = {}
        self.editor.addWidget(self.mode, 2, 0, 1, 4)
        self.editor.addWidget(self.restore, 2, 5, 1, 4)

        layout = QHBoxLayout(body)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(12)
        layout.addWidget(self.table, 1)
        layout.addLayout(self.editor)
        self.setWidget(body)

        self._redraw_timer = QTimer(self)
        self._redraw_timer.setSingleShot(True)
        self._redraw_timer.setInterval(600)
        self._redraw_timer.timeout.connect(self.c.redraw)
        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_MS)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()

    # -- structure -------------------------------------------------------------

    def _build_value_editors(self) -> None:
        for widgets in self._value_widgets.values():
            for w in widgets:
                self.editor.removeWidget(w)
                w.deleteLater()
        self._value_widgets = {}
        for k, etype in enumerate(self._types):
            name = self.aw.qmc.Betypesf(etype)
            label = QLabel(name)
            minus = step_button('−', f'{name}減 {VALUE_STEP}')
            plus = step_button('+', f'{name}加 {VALUE_STEP}')
            spin = QSpinBox()
            spin.setRange(int(self.aw.eventslidermin[etype]), int(self.aw.eventslidermax[etype]))
            spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
            spin.setKeyboardTracking(False)
            spin.setAccessibleName(name)
            spin.valueChanged.connect(lambda v, t=etype: self._set_value(t, v))
            minus.clicked.connect(lambda _=False, sp=spin: sp.setValue(sp.value() - VALUE_STEP))
            plus.clicked.connect(lambda _=False, sp=spin: sp.setValue(sp.value() + VALUE_STEP))
            row, col = k % 2, 5 + 4 * (k // 2)
            for offset, w in enumerate((label, minus, spin, plus)):
                self.editor.addWidget(w, row, col + offset)
            self._value_widgets[etype] = (label, minus, spin, plus)

    def _rebuild(self) -> None:
        qmc = self.aw.qmc
        types = sorted({qmc.backgroundEtypes[i] for g in self._groups for i in g})
        if types != self._types:
            self._types = types
            self._build_value_editors()
        self.table.blockSignals(True)
        self.table.setRowCount(2 + len(self._types))
        self.table.setVerticalHeaderLabels(['時間', '溫度'] + [qmc.Betypesf(t) for t in self._types])
        self.table.setColumnCount(len(self._groups))
        for col in range(len(self._groups)):
            for row in range(self.table.rowCount()):
                item = QTableWidgetItem('')
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, col, item)
        column = self._selected_column()
        if column is None:
            self._selected = None
            self.table.clearSelection()
        else:
            self.table.selectColumn(column)
        self.table.blockSignals(False)
        vh = self.table.verticalHeader()
        hbar = self.table.horizontalScrollBar()
        if vh is not None:
            self.table.setFixedHeight(vh.defaultSectionSize() * self.table.rowCount() + (hbar.sizeHint().height() if hbar is not None else 16) + 4)

    def _selected_column(self) -> int|None:
        if self._selected is not None:
            for col, group in enumerate(self._groups):
                if self._selected in group:
                    return col
        return None

    def _selected_group(self) -> list[int]:
        col = self._selected_column()
        return self._groups[col] if col is not None else []

    def _selection_changed(self) -> None:
        cols = {idx.column() for idx in self.table.selectedIndexes()}
        self._selected = self._groups[min(cols)][0] if cols and min(cols) < len(self._groups) else None
        self.refresh()

    # -- actions -----------------------------------------------------------------

    def _move(self, delta:float, by_temp:bool) -> None:
        self.c.move_group(self._selected_group(), delta, by_temp)
        self._redraw_timer.start()
        self.refresh()

    def _set_value(self, etype:int, value:int) -> None:
        for i in self._selected_group():
            if self.aw.qmc.backgroundEtypes[i] == etype and value != self.c.event_value(i):
                self.c.set_event_value(i, value)
                self._redraw_timer.start()
        self.refresh()

    def _restore_all(self) -> None:
        self.c.restore_all()
        self._redraw_timer.start()
        self.refresh()

    # -- display -------------------------------------------------------------------

    def refresh(self) -> None:
        try:
            qmc = self.aw.qmc
            self.c.sync_background()
            groups = self.c.groups()
            if groups != self._groups or self.table.columnCount() != len(groups):
                self._groups = groups
                self._rebuild()
            self.mode.setText(f'回放依據：{self.c.replay_mode()}')
            self.restore.setEnabled(self.c.any_modified())
            last:dict[int, int] = {}
            first_pending = -1
            selected_col = self._selected_column()
            for col, group in enumerate(self._groups):
                done = all(self.c.executed(i) for i in group)
                changed = any(self.c.modified(i) for i in group)
                if not done and first_pending < 0:
                    first_pending = col
                temp = self.c.event_temp(group[0])
                own = {qmc.backgroundEtypes[i]: self.c.event_value(i) for i in group}
                last.update(own)
                texts = [format_time(self.c.event_time(group[0])), '--' if temp is None else f'{temp:.0f}°']
                texts += [str(last[t]) if t in last else '–' for t in self._types]
                for row, text in enumerate(texts):
                    item = self.table.item(row, col)
                    if item is None:
                        continue
                    item.setText(text)
                    is_own = row < 2 or self._types[row - 2] in own
                    if col == selected_col:
                        continue # selection colours
                    item.setForeground(QColor('#B3B8C7' if done else (INK if is_own else '#B3B8C7')))
                    item.setBackground(QColor(SUNKEN if done else (CYAN_100 if changed else '#FFFFFF')))
            if first_pending != self._first_pending:
                self._first_pending = first_pending
                if first_pending >= 0 and selected_col is None:
                    item = self.table.item(0, first_pending)
                    if item is not None:
                        self.table.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtCenter)
            # editor
            group = self._selected_group()
            editable = bool(group) and not any(self.c.executed(i) for i in group)
            if group:
                temp = self.c.event_temp(group[0])
                self.temp_label.setText('--' if temp is None else f'{temp:.0f}°')
                self.time_label.setText(format_time(self.c.event_time(group[0])))
            else:
                self.temp_label.setText('--')
                self.time_label.setText('--:--')
            for w in (self.temp_minus, self.temp_plus, self.time_minus, self.time_plus):
                w.setEnabled(editable)
            own_events = {qmc.backgroundEtypes[i]: i for i in group}
            for etype, (_label, minus, spin, plus) in self._value_widgets.items():
                enabled = editable and etype in own_events
                for w in (minus, spin, plus):
                    w.setEnabled(enabled)
                if etype in own_events and not spin.hasFocus() and spin.value() != self.c.event_value(own_events[etype]):
                    spin.blockSignals(True)
                    spin.setValue(self.c.event_value(own_events[etype]))
                    spin.blockSignals(False)
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)


class PlaybackPanel(QDockWidget):
    """Requirement 2: state display, takeover/resume button and manual value entry (+, -, typed number)."""

    def __init__(self, aw:'ApplicationWindow') -> None:
        super().__init__('回放控制', aw)
        self.aw = aw
        self.c = PlaybackController(aw)
        self.strip = SetpointStrip(aw, self.c)
        self._slider_signature:tuple[tuple[int, str, int, int], ...]|None = None
        self._spins:dict[int, QSpinBox] = {}
        self.setObjectName('fugoPlaybackPanel')
        self.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        self.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable | QDockWidget.DockWidgetFeature.DockWidgetFloatable)

        body = QWidget()
        body.setStyleSheet(PANEL_STYLE + f'QWidget#fugoPanelBody {{ background: {PAPER}; }}')
        body.setObjectName('fugoPanelBody')
        self.status = QLabel('')
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.toggle = QPushButton('')
        self.toggle.setObjectName('primary')
        self.toggle.clicked.connect(self._toggle)
        self.hint = QLabel('')
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet(f'font-size: 12px; color: {INK_MUTED};')
        self.by_temp = QPushButton('改成依豆溫回放')
        self.by_temp.clicked.connect(self._replay_by_bt)
        self.sliders_box = QWidget()
        self.sliders_layout = QGridLayout(self.sliders_box)
        self.sliders_layout.setContentsMargins(0, 0, 0, 0)
        self.sliders_layout.setHorizontalSpacing(6)
        self.sliders_layout.setVerticalSpacing(8)

        layout = QVBoxLayout(body)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)
        layout.addWidget(self.status)
        layout.addWidget(self.toggle)
        layout.addWidget(self.hint)
        layout.addWidget(self.by_temp)
        layout.addWidget(self.sliders_box)
        layout.addStretch(1)
        body.setMinimumWidth(230)
        self.setWidget(body)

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

    def _rebuild_sliders(self, signature:tuple[tuple[int, str, int, int], ...]) -> None:
        while self.sliders_layout.count():
            item = self.sliders_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        self._spins = {}
        for row, (n, name, vmin, vmax) in enumerate(signature):
            label = QLabel(name)
            label.setStyleSheet('font-size: 16px;')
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

    def refresh(self) -> None:
        try:
            aw = self.aw
            self.c.watch_roast_end()
            self.c.sync_background()
            signature = tuple((n, aw.qmc.etypesf(n), int(aw.eventslidermin[n]), int(aw.eventslidermax[n]))
                    for n in range(4) if aw.eventslidervisibilities[n])
            if signature != self._slider_signature:
                self._slider_signature = signature
                self._rebuild_sliders(signature)
            for n, spin in self._spins.items():
                v = int(aw.eventslidervalues[n])
                if not spin.hasFocus() and spin.value() != v:
                    spin.blockSignals(True)
                    spin.setValue(v)
                    spin.blockSignals(False)
            has_bg = self.c.has_background_events()
            self.by_temp.setVisible(has_bg and aw.qmc.replayType == 0)
            mode = f'回放依據：{self.c.replay_mode()}。'
            if not has_bg:
                self.status.setText('無背景事件')
                self.status.setStyleSheet(status_chip_style('#DCE2E5', INK))
                self.toggle.setText('手動接手')
                self.toggle.setEnabled(False)
                self.hint.setText('載入含火力、風力事件的背景曲線後才能回放。')
            elif self.c.is_playing():
                self.status.setText('回放中')
                self.status.setStyleSheet(status_chip_style(SUCCESS, '#FFFFFF'))
                self.toggle.setText('手動接手')
                self.toggle.setEnabled(True)
                self.hint.setText(mode + '依背景曲線自動送出事件。' if self.c.playback_configured()
                    else '注意：「設定 → 事件 → 回放」裡沒有勾選任何要回放的事件類型。')
            else:
                self.status.setText('手動中')
                self.status.setStyleSheet(status_chip_style(WARNING, '#14183C'))
                self.toggle.setText('接回曲線')
                self.toggle.setEnabled(True)
                self.hint.setText(mode + '回放已暫停，由你調整。接回後從下一個還沒執行的事件起繼續。')
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)


_panel:PlaybackPanel|None = None # module level reference keeps the panel alive

def install_playback_panel(aw:'ApplicationWindow') -> PlaybackPanel:
    global _panel # pylint: disable=global-statement
    _panel = PlaybackPanel(aw)
    aw.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, _panel)
    aw.addDockWidget(Qt.DockWidgetArea.TopDockWidgetArea, _panel.strip)
    return _panel
