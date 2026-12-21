#
# ABOUT
# FUGO CAFFE modification of Artisan (Coffed 5kg):
#   requirement 2  pause background event playback (manual takeover) and resume it
#   requirement 3  edit the not yet executed background playback events while roasting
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
from PyQt6.QtWidgets import (QAbstractItemView, QDialog, QDockWidget, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from artisanlib.util import deserialize, serialize, encodeLocalStrict

if TYPE_CHECKING:
    from artisanlib.main import ApplicationWindow # pylint: disable=unused-import

_log: Final[logging.Logger] = logging.getLogger(__name__)

REFRESH_MS: Final[int] = 300
VALUE_STEP: Final[int] = 5   # +/- buttons change a value by this much
TIME_STEP: Final[int] = 5    # +/- buttons move an event by this many seconds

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
            self._paused_by_us = False
            self.aw.updatePlaybackIndicatorSignal.emit()
            self.aw.sendmessage('接回曲線：從下一個還沒執行的事件起繼續回放')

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

    def executed(self, i:int) -> bool:
        qmc = self.aw.qmc
        if not qmc.flagstart:
            return False
        if i in qmc.replayedBackgroundEvents:
            return True
        if qmc.backgroundPlaybackEvents and qmc.replayType != 0:
            # replay by temperature: an event is pending until Artisan really fired it
            return False
        return float(qmc.timeB[qmc.backgroundEvents[i]]) <= self.now()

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

    def move_event(self, i:int, delta_seconds:float) -> None:
        """Moves event i in time. It cannot pass its neighbours of the same type, the current roast time or DROP."""
        if self.executed(i):
            return
        qmc = self.aw.qmc
        times = [float(t) for t in qmc.timeB]
        idx = qmc.backgroundEvents[i]
        etype = qmc.backgroundEtypes[i]
        same = [qmc.backgroundEvents[j] for j in range(len(qmc.backgroundEvents)) if j != i and qmc.backgroundEtypes[j] == etype]
        lower = max([e + 1 for e in same if e <= idx and e + 1 <= idx] + [0])
        upper = min([e - 1 for e in same if e > idx] + [len(times) - 1])
        if qmc.timeindexB[6] > 0:
            upper = min(upper, qmc.timeindexB[6])
        if qmc.flagstart:
            lower = max(lower, bisect.bisect_right(times, self.now() + 1)) # never into the past
        qmc.backgroundEvents[i] = move_event_index(times, idx, delta_seconds, lower, upper)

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


class SetpointDialog(QDialog):
    """Requirement 3: list of the background playback events; the pending ones can be changed."""

    def __init__(self, aw:'ApplicationWindow', controller:PlaybackController) -> None:
        super().__init__(aw)
        self.aw = aw
        self.c = controller
        self._rows:list[int] = []
        self._widgets:list[dict[str, QWidget]] = []
        self.setWindowTitle('修改設定點')
        self.setStyleSheet(PANEL_STYLE + 'QDialog { background: #FFFFFF; }')
        self.resize(720, 760)

        self.header = QLabel('')
        self.header.setStyleSheet(f'font-size: 13px; color: {INK_MUTED};')
        self.clock = QLabel('')
        self.clock.setStyleSheet(f'font-family: {MONO_FONT}; font-size: 28px; font-weight: 600; color: {NAVY};')
        self.state = QLabel('')
        top = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel('修改設定點')
        title.setStyleSheet(f'font-size: 24px; font-weight: 600; color: {NAVY};')
        title_box.addWidget(title)
        title_box.addWidget(self.header)
        top.addLayout(title_box, 1)
        top.addWidget(self.clock, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.state, 0, Qt.AlignmentFlag.AlignVCenter)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(['時間', '類型', '數值', '狀態'])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(False)
        vh = self.table.verticalHeader()
        if vh is not None:
            vh.setVisible(False)
            vh.setDefaultSectionSize(54)
        hh = self.table.horizontalHeader()
        if hh is not None:
            hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
            hh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
            hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.setStyleSheet('QTableWidget { border: none; background: #FFFFFF; } QHeaderView::section { background: #FFFFFF; border: none;'
            f' border-bottom: 1px solid rgba(32,39,94,0.28); padding: 6px; color: {INK_MUTED}; font-size: 12px; }}')

        self.note = QLabel('改完立即生效，到點照新數值送出。烘完自動另存成新的背景曲線檔，原檔不覆蓋。')
        self.note.setWordWrap(True)
        self.note.setStyleSheet('font-size: 13px;')
        self.restore = QPushButton('全部還原')
        self.restore.clicked.connect(self._restore_all)
        close = QPushButton('關閉')
        close.setObjectName('primary')
        close.clicked.connect(self.close)
        bottom = QHBoxLayout()
        bottom.addWidget(self.note, 1)
        bottom.addWidget(self.restore)
        bottom.addWidget(close)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 16)
        layout.setSpacing(12)
        layout.addLayout(top)
        layout.addWidget(self.table, 1)
        layout.addLayout(bottom)

        self._redraw_timer = QTimer(self)
        self._redraw_timer.setSingleShot(True)
        self._redraw_timer.setInterval(600)
        self._redraw_timer.timeout.connect(self.c.redraw)
        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_MS)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()

    def _step_button(self, text:str, tip:str) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName('step')
        b.setToolTip(tip)
        b.setAccessibleName(tip)
        return b

    def _build(self) -> None:
        self._rows = self.c.event_rows()
        self._widgets = []
        self.table.setRowCount(len(self._rows))
        for r, i in enumerate(self._rows):
            etype = self.aw.qmc.backgroundEtypes[i]
            # time cell: - mm:ss +
            t_minus = self._step_button('−', f'提早 {TIME_STEP} 秒')
            t_plus = self._step_button('+', f'延後 {TIME_STEP} 秒')
            t_label = QLabel('')
            t_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            t_label.setMinimumWidth(72)
            t_minus.clicked.connect(lambda _=False, i=i: self._move(i, -TIME_STEP))
            t_plus.clicked.connect(lambda _=False, i=i: self._move(i, TIME_STEP))
            t_cell = QWidget()
            tl = QHBoxLayout(t_cell)
            tl.setContentsMargins(6, 4, 6, 4)
            for w in (t_minus, t_label, t_plus):
                tl.addWidget(w)
            self.table.setCellWidget(r, 0, t_cell)
            # type
            self.table.setItem(r, 1, QTableWidgetItem(self.aw.qmc.Betypesf(etype)))
            # value cell: - spin +
            v_minus = self._step_button('−', f'減 {VALUE_STEP}')
            v_plus = self._step_button('+', f'加 {VALUE_STEP}')
            spin = QSpinBox()
            spin.setRange(self.aw.eventslidermin[etype], self.aw.eventslidermax[etype])
            spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
            spin.setKeyboardTracking(False)
            spin.setValue(self.c.event_value(i))
            spin.valueChanged.connect(lambda v, i=i: self._set_value(i, v))
            v_minus.clicked.connect(lambda _=False, s=spin: s.setValue(s.value() - VALUE_STEP))
            v_plus.clicked.connect(lambda _=False, s=spin: s.setValue(s.value() + VALUE_STEP))
            v_cell = QWidget()
            vl = QHBoxLayout(v_cell)
            vl.setContentsMargins(6, 4, 6, 4)
            for w in (v_minus, spin, v_plus):
                vl.addWidget(w)
            self.table.setCellWidget(r, 2, v_cell)
            self.table.setItem(r, 3, QTableWidgetItem(''))
            self._widgets.append({'t_minus': t_minus, 't_plus': t_plus, 't_label': t_label, 'v_minus': v_minus, 'v_plus': v_plus, 'spin': spin})

    def _move(self, i:int, delta:int) -> None:
        self.c.move_event(i, delta)
        self._redraw_timer.start()
        self.refresh()

    def _set_value(self, i:int, value:int) -> None:
        if value != self.c.event_value(i):
            self.c.set_event_value(i, value)
            self._redraw_timer.start()
            self.refresh()

    def _restore_all(self) -> None:
        self.c.restore_all()
        self._redraw_timer.start()
        self.refresh()

    def refresh(self) -> None:
        try:
            if self.c.sync_background() or self._rows != self.c.event_rows():
                self._build()
            qmc = self.aw.qmc
            name = os.path.basename(str(qmc.backgroundpath)) if qmc.backgroundpath else '（未載入）'
            self.header.setText(f'背景曲線　{name}')
            if self.c.roasting():
                self.clock.setText(format_time(self.c.now() - float(qmc.timex[qmc.timeindex[0]])))
            else:
                self.clock.setText('--:--')
            playing = self.c.is_playing()
            self.state.setText('回放中' if playing else '手動中')
            self.state.setStyleSheet(status_chip_style(SUCCESS if playing else WARNING, '#FFFFFF' if playing else '#14183C', 15))
            self.restore.setEnabled(self.c.any_modified())
            for r, i in enumerate(self._rows):
                w = self._widgets[r]
                done = self.c.executed(i)
                changed = self.c.modified(i)
                for key in ('t_minus', 't_plus', 'v_minus', 'v_plus', 'spin'):
                    w[key].setEnabled(not done)
                    w[key].setVisible(key == 'spin' or not done)
                colour = INK_MUTED if done else INK
                label = w['t_label']
                assert isinstance(label, QLabel)
                label.setText(format_time(self.c.event_time(i)))
                label.setStyleSheet(f'font-family: {MONO_FONT}; font-size: 20px; font-weight: 600; color: {colour};')
                spin = w['spin']
                assert isinstance(spin, QSpinBox)
                if not spin.hasFocus() and spin.value() != self.c.event_value(i):
                    spin.blockSignals(True)
                    spin.setValue(self.c.event_value(i))
                    spin.blockSignals(False)
                status = '已執行' if done else (f'已修改（原 {self.c.original_text(i)}）' if changed else '等待執行')
                for col, text in ((1, None), (3, status)):
                    item = self.table.item(r, col)
                    if item is not None:
                        if text is not None:
                            item.setText(text)
                        item.setForeground(Qt.GlobalColor.gray if done else Qt.GlobalColor.black)
                        item.setBackground(Qt.GlobalColor.white)
                for col in (0, 2):
                    cell = self.table.cellWidget(r, col)
                    if cell is not None:
                        cell.setStyleSheet(f'background: {CYAN_100 if (changed and not done) else "#FFFFFF"};')
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)


def status_chip_style(background:str, colour:str, size:int = 16) -> str:
    return (f'background: {background}; color: {colour}; border-radius: 14px; padding: 5px 14px;'
            f' font-size: {size}px; font-weight: 700; letter-spacing: 2px;')


class PlaybackPanel(QDockWidget):
    """Requirement 2: state display, takeover/resume button and manual value entry (+, -, typed number)."""

    def __init__(self, aw:'ApplicationWindow') -> None:
        super().__init__('回放控制', aw)
        self.aw = aw
        self.c = PlaybackController(aw)
        self._dialog:SetpointDialog|None = None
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
        self.sliders_box = QWidget()
        self.sliders_layout = QGridLayout(self.sliders_box)
        self.sliders_layout.setContentsMargins(0, 0, 0, 0)
        self.sliders_layout.setHorizontalSpacing(6)
        self.sliders_layout.setVerticalSpacing(8)
        self.edit = QPushButton('修改設定點')
        self.edit.clicked.connect(self.open_setpoints)

        layout = QVBoxLayout(body)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)
        layout.addWidget(self.status)
        layout.addWidget(self.toggle)
        layout.addWidget(self.hint)
        layout.addWidget(self.sliders_box)
        layout.addWidget(self.edit)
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

    def open_setpoints(self) -> None:
        if self._dialog is None:
            self._dialog = SetpointDialog(self.aw, self.c)
        self._dialog.show()
        self._dialog.raise_()
        self._dialog.activateWindow()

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
            minus = QPushButton('−')
            minus.setObjectName('step')
            minus.setAccessibleName(f'{name}減 {VALUE_STEP}')
            plus = QPushButton('+')
            plus.setObjectName('step')
            plus.setAccessibleName(f'{name}加 {VALUE_STEP}')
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
                self.hint.setText('依背景曲線自動送出事件。' if self.c.playback_configured()
                    else '注意：「設定 → 事件 → 回放」裡沒有勾選任何要回放的事件類型。')
            else:
                self.status.setText('手動中')
                self.status.setStyleSheet(status_chip_style(WARNING, '#14183C'))
                self.toggle.setText('接回曲線')
                self.toggle.setEnabled(True)
                self.hint.setText('回放已暫停，由你調整。接回後從下一個還沒執行的事件起繼續。')
            self.edit.setEnabled(has_bg)
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)


_panel:PlaybackPanel|None = None # module level reference keeps the panel alive

def install_playback_panel(aw:'ApplicationWindow') -> PlaybackPanel:
    global _panel # pylint: disable=global-statement
    _panel = PlaybackPanel(aw)
    aw.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, _panel)
    return _panel
