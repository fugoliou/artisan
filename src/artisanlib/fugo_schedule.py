#
# ABOUT
# FUGO CAFFE modification of Artisan (Coffed 5kg):
#   today's roast schedule (left panel), one key to prepare the next roast, parameters per bean
#   (start values, first crack, end-of-roast rule) and the end-of-roast strip above the chart.
#
# Everything is done through Artisan's own functions: OFF/RESET/ON/START, the background loader, the event
# sliders (start values) and the FC button's function. Nothing is sent to the machine at the end of a roast:
# the Santoker protocol of Artisan has no command for the drop door or the cooler, so the end is announced
# on screen and by sound, and the operator drops the beans.
#
# The rules and the stored data live in artisanlib/fugo_roastplan.py (no GUI, unit tested).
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

import logging
import os
from typing import Any, Final, TYPE_CHECKING

from PyQt6.QtCore import QEasingCurve, QMimeData, QPoint, QPropertyAnimation, QTimer, QVariantAnimation, Qt
from PyQt6.QtGui import QDrag
from PyQt6.QtWidgets import (QApplication, QGraphicsOpacityEffect, QProgressBar, QBoxLayout, QCheckBox, QDockWidget, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QMessageBox,
    QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from artisanlib.util import decodeLocalStrict, deserialize, getDataDirectory
from artisanlib import fugo_files, fugo_playback
from artisanlib.fugo_disconnect import AlarmSound
from artisanlib.fugo_playback import (CYAN_100, HAN_FONT, INK_MUTED, MONO_FONT, NAVY, PANEL_STYLE, PAPER, SUCCESS, WARNING, format_time,
    status_chip_style, step_button)
from artisanlib.fugo_style import WELL, corner_frame, panel_sheet, set_props, theme
from artisanlib.fugo_roastplan import (FINISH, IDLE, PLAN_FILENAME, RUNNING, WAIT_TEMP, WAIT_TIME, RoastPlan, bean_key, bean_subtitle,
    bean_title, end_decision)

if TYPE_CHECKING:
    from artisanlib.main import ApplicationWindow # pylint: disable=unused-import

_log: Final[logging.Logger] = logging.getLogger(__name__)

REFRESH_MS: Final[int] = 300
DANGER: Final[str] = '#A63A3A'
FC_BELOW: Final[float] = 5.0     # degrees the bean has to have been below its first crack temperature before
FC_MIN_TIME: Final[float] = 120.0  # seconds after CHARGE before first crack is marked automatically


class RoastDirector:
    """Watches the roast: marks first crack, applies the end-of-roast rule, keeps the schedule in step
    and runs the 'prepare next roast' sequence."""

    def __init__(self, aw:'ApplicationWindow', plan:RoastPlan) -> None:
        self.aw = aw
        self.plan = plan
        self.sound = AlarmSound(aw)
        self.state:str = IDLE
        self.left:float|None = None
        self.silenced:bool = False
        self.preparing:bool = False
        self._roasting:bool = False
        self._fc_auto_tried:bool = False
        self._fc_below:bool = False
        self._fc_auto_idx:int = -1
        self._fc_seen:int = 0
        self._finished:bool = False
        self._dropped:bool = False
        self._sounding:bool = False
        self._wait_ticks:int = 0
        self._adopted:set[str] = set()

    # -- which bean ------------------------------------------------------------------------------

    def current_path(self) -> str:
        """The curve being roasted: that of the schedule, else whatever background is loaded."""
        # the background that is loaded decides: a roast of the schedule that was given up, with another curve
        # loaded by hand afterwards, must not go on naming the bean
        background = str(self.aw.qmc.backgroundpath or '')
        if background:
            return background
        current = self.plan.current()
        return str(current['path']) if current is not None else ''

    def current_key(self) -> str:
        path = self.current_path()
        if not path:
            return ''
        self.adopt_params(path)
        return bean_key(path)

    def adopt_params(self, path:str) -> None:
        """A curve without parameters of its own takes those of the curve it stems from: a roast record names the
        background it was roasted with. Looked up once per file."""
        key = bean_key(path)
        if path in self._adopted:
            return
        self._adopted.add(path)
        try:
            self.plan.attach(path)   # the parameters inside the file count; changes are written into it from here on
            if self.plan.has_params(key):
                return
            seen = {path}
            source = path
            for _ in range(5):   # the record of a record of ...
                profile = deserialize(source) if os.path.isfile(source) else None
                source = decodeLocalStrict(str(profile.get('backgroundpath', ''))) if profile else ''
                if not source or source in seen:
                    return
                seen.add(source)
                self.plan.attach(source)
                if self.plan.inherit(key, bean_key(source)):
                    self.aw.sendmessage(f'這條曲線沿用「{bean_title(source)}」的參數')
                    return
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)

    # -- readings ----------------------------------------------------------------------------------

    def roasting(self) -> bool:
        qmc = self.aw.qmc
        return bool(qmc.flagstart) and qmc.timeindex[0] > -1

    def bt(self) -> float|None:
        series = self.aw.qmc.temp2
        if len(series) > 0 and series[-1] is not None and series[-1] != -1:
            return float(series[-1])
        return None

    def first_crack(self) -> tuple[float, float]|None:
        """(bean temperature, roast time in seconds) of first crack of the running roast."""
        qmc = self.aw.qmc
        idx = qmc.timeindex[2]
        if idx > 0 and idx < len(qmc.timex) and idx < len(qmc.temp2):
            return float(qmc.temp2[idx]), float(qmc.timex[idx] - qmc.timex[max(0, qmc.timeindex[0])])
        return None

    def development(self) -> float|None:
        qmc = self.aw.qmc
        idx = qmc.timeindex[2]
        if idx > 0 and idx < len(qmc.timex):
            return float(qmc.timex[-1] - qmc.timex[idx])
        return None

    # -- the roast ---------------------------------------------------------------------------------

    def _stop_sound(self) -> None:
        if self._sounding:
            self.sound.stop()
            self._sounding = False

    def silence(self) -> None:
        self.silenced = True
        self._stop_sound()

    def tick(self) -> None:
        try:
            qmc = self.aw.qmc
            roasting = self.roasting()
            if roasting and not self._roasting:
                self._fc_auto_tried = False
                self._fc_below = False
                self._fc_auto_idx = -1
                self._fc_seen = 0
                self._finished = self._dropped = self.silenced = False
                path = self.current_path()
                if path:   # the record is saved under the name of the bean roasted (file name, ~title)
                    qmc.title = bean_title(path)
            self._roasting = roasting
            key = self.current_key()
            if not roasting or not key:
                self.state, self.left = IDLE, None
                self._stop_sound()
                return
            params = self.plan.params(key)
            bt = self.bt()
            if qmc.timeindex[6] > 0:
                # dropped: the roast of the schedule is done
                self.state, self.left = IDLE, None
                self._stop_sound()
                if not self._dropped:
                    self._dropped = True
                    self.plan.finish_current()
                return
            # first crack: marked by Artisan's own function once the bean climbs to its temperature. The charge
            # temperature may lie above it, so the bean has to have been clearly below first (FC_BELOW degrees),
            # and the roast has to be FC_MIN_TIME seconds old. This does not rely on Artisan finding the turning point.
            fc_temp = None if params['fc_temp'] is None else float(params['fc_temp'])
            if fc_temp is not None and bt is not None and bt < fc_temp - FC_BELOW:
                self._fc_below = True
            age = float(qmc.timex[-1] - qmc.timex[qmc.timeindex[0]]) if len(qmc.timex) > qmc.timeindex[0] else 0.0
            if (qmc.timeindex[2] == 0 and not self._fc_auto_tried and params['fc_auto'] and fc_temp is not None
                    and self._fc_below and age >= FC_MIN_TIME and bt is not None and bt >= fc_temp):
                self._fc_auto_tried = True
                qmc.mark1Cstart()
                self._fc_auto_idx = qmc.timeindex[2]
                self.aw.sendmessage(f'自動標記一爆：豆溫 {bt:.1f}°')
            idx = qmc.timeindex[2]
            if idx > 0 and idx != self._fc_seen:
                self._fc_seen = idx
                fc = self.first_crack()
                if fc is not None:
                    self.plan.set_param(key, 'fc_time', round(fc[1]))
                    if idx != self._fc_auto_idx:
                        # marked by the operator: this corrects the temperature kept for the bean
                        self.plan.set_param(key, 'fc_temp', round(fc[0], 1))
                        self.aw.sendmessage(f'一爆由你標記：這款豆的一爆溫度更新為 {fc[0]:.1f}°')
            state, left = end_decision(bt, self.development(), params)
            if state == FINISH:
                self._finished = True
            if self._finished:
                state, left = FINISH, None   # once reached it stays, whatever the temperature does
                if not self._sounding and not self.silenced:
                    self.sound.start()
                    self._sounding = True
                    self.aw.sendmessage('到達結束條件：請下豆')
            self.state, self.left = state, left
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)

    # -- prepare the next roast ------------------------------------------------------------------------

    def prepare_next(self) -> None:
        """One key: end and save this roast, reset, load the next curve of the schedule, start monitoring and
        recording, and send the start values of the bean."""
        qmc = self.aw.qmc
        if self.preparing:
            return
        if getattr(self.aw.app, 'artisanviewerMode', False):
            QMessageBox.warning(self.aw, '準備下一鍋', '這個視窗是「只能檢視」模式：已經有另一個 Artisan 在執行。\n請把所有 Artisan 視窗關掉，再重新開啟。')
            return
        if not self.plan.queue():
            QMessageBox.information(self.aw, '準備下一鍋', '排程是空的，請先按「＋ 加一鍋」。')
            return
        path = str(self.plan.queue()[0]['path'])
        if not os.path.isfile(path):
            QMessageBox.warning(self.aw, '準備下一鍋', f'找不到下一鍋的曲線檔：\n{path}\n請把它從排程刪掉再加一次。')
            return
        if self.roasting() and qmc.timeindex[6] == 0 and QMessageBox.question(self.aw, '準備下一鍋',
                '這一鍋還沒標記下豆。\n確定要結束這一鍋並準備下一鍋嗎？') != QMessageBox.StandardButton.Yes:
            return
        self.preparing = True
        self._stop_sound()
        self._wait_ticks = 0
        if qmc.flagon:
            qmc.OffMonitor()   # Artisan ends the recording and saves it if automatic saving is set up
        QTimer.singleShot(300, self._prepare_reset)

    @staticmethod
    def same_file(a:str, b:str) -> bool:
        try:
            return bool(a and b) and os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
        except Exception: # pylint: disable=broad-except
            return False

    def load_background(self, path:str) -> bool:
        """Makes this curve file the background, through Artisan's own loader, and checks that it really is.
        If it is not (file gone, not readable, refused by Artisan) no background is left: False."""
        aw = self.aw
        qmc = aw.qmc
        try:
            panel = getattr(fugo_playback, '_panel', None)
            if panel is not None:   # edits of the background before are not carried into this one
                panel.c._restore_due = False   # pylint: disable=protected-access
            if os.path.isfile(path):
                aw.loadbackgroundRedraw(path, False, True)
            if qmc.backgroundprofile is not None and self.same_file(str(qmc.backgroundpath or ''), path):
                return True
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
        try:
            aw.deleteBackground()   # not the curve wanted: none at all rather than the one of the roast before
            qmc.redraw()
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
        return False

    def _abort(self, text:str) -> None:
        self.preparing = False
        self.aw.sendmessage(text)

    def _prepare_reset(self) -> None:
        try:
            qmc = self.aw.qmc
            # (the ON button is disabled by Artisan from OFF until its close down, automatic saving included, is done)
            busy = bool(qmc.flagon or qmc.flagstart or getattr(qmc, 'flagsamplingthreadrunning', False)
                or not self.aw.buttonONOFF.isEnabled())
            if (busy or self._wait_ticks == 0) and self._wait_ticks < 60:
                # Artisan is still closing down (it ends the recording and saves it after the last sample);
                # one more round after it is done, so its queued work has run
                self._wait_ticks = self._wait_ticks + 1 if busy else 60
                QTimer.singleShot(250, self._prepare_reset)
                return
            try:   # the curve of the roast just ended is saved with its set points before the reset clears it
                panel = getattr(fugo_playback, '_panel', None)
                if panel is not None:
                    panel.c.watch_roast_end()
            except Exception as e: # pylint: disable=broad-except
                _log.exception(e)
            if not qmc.reset(redraw=True, soundOn=False):   # Artisan asks to save unsaved data itself
                self._abort('準備下一鍋已取消')
                return
            queue = self.plan.queue()
            if not queue:
                self._abort('排程是空的')
                return
            path = str(queue[0]['path'])
            # the curve the parameters come from becomes the background; without it nothing goes on:
            # the roast before must never be replayed under the name of this one
            if not self.load_background(path):
                self.preparing = False
                self.aw.sendmessage('準備下一鍋已停止：背景曲線沒有載入')
                QMessageBox.warning(self.aw, '準備下一鍋', f'下一鍋的背景曲線載入不了：\n{path}\n\n'
                    '舊的背景已經清掉，沒有開始記錄。\n請確認這個檔案還在、打得開，或把它從排程拿掉再加一次。')
                return
            self.plan.start_next()
            qmc.title = bean_title(path)   # used by the automatic file name (~title)
            qmc.turn_playback_event_ON()   # a scheduled curve is there to be replayed
            self.aw.updatePlaybackIndicatorSignal.emit()
            self.aw.dashboard.hide_dashboard()
            qmc.ToggleMonitor()
            QTimer.singleShot(2000, self._prepare_start)
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
            self._abort(f'準備下一鍋失敗：{e}')

    def _prepare_start(self) -> None:
        try:
            qmc = self.aw.qmc
            if not qmc.flagon:
                self._abort('無法開始監看：請確認與烘豆機的連線')
                return
            if not qmc.flagstart:
                qmc.ToggleRecorder()
            QTimer.singleShot(1500, self._prepare_values)
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
            self._abort(f'準備下一鍋失敗：{e}')

    def _prepare_values(self) -> None:
        try:
            sent = self.send_start_values()
            self.aw.sendmessage(f'下一鍋已準備好：{bean_title(self.current_path())}' + (f'（已送出 {sent}）' if sent else '') + '，可以入豆')
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
        self.preparing = False

    def send_start_values(self) -> str:
        """Sends the start values of the bean through Artisan's own slider path (as a manual change would be)."""
        aw = self.aw
        key = self.current_key()
        if not key:
            return ''
        start = self.plan.params(key)['start']
        sent:list[str] = []
        for n in range(4):
            name = aw.qmc.etypesf(n)
            if name in start and start[name] is not None:
                value = max(int(aw.eventslidermin[n]), min(int(aw.eventslidermax[n]), int(start[name])))
                aw.moveslider(n, value, forceLCDupdate=True)
                aw.sliderReleased(n, force=True)
                sent.append(f'{name} {value}')
        return '、'.join(sent)


# the cards are styled by the designed sheet (QFrame[pot=...]); these are the sizes of what is inside
CARD_STYLE: Final[str] = (
    'QFrame[pot="now"] QLabel#name { font-size: 18px; }'
    'QFrame[pot="next"] QLabel#name, QFrame[pot="later"] QLabel#name { font-size: 16px; }'
    'QFrame[pot][picked="yes"] { border: 2px solid #4FC3E9; }'
    'QFrame[pot] QLabel#tag { font-size: 13px; font-weight: 700; }'
    'QFrame[pot] QLabel#info { font-size: 15px; font-weight: 500; }'
    'QFrame[pot] QLabel#sub { font-size: 13px; color: #A3192A; font-weight: 500; }'
    'QFrame[pot] QLabel#count { font-family: "IBM Plex Mono", "Consolas", "Noto Sans TC", "Microsoft JhengHei"; font-size: 16px; font-weight: 700; color: #14658A; }'
    'QPushButton#mini { min-width: 20px; min-height: 28px; max-height: 28px; padding: 0; font-size: 15px; }'
    # a thin scroll bar: when the list gets long the cards keep (nearly) their width
    'QScrollBar:vertical { width: 8px; background: transparent; margin: 0; }'
    'QScrollBar::handle:vertical { background: #98A1AE; border-radius: 4px; min-height: 30px; }'
    'QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }')


CARD_MIME: Final[str] = 'application/x-fugo-card'   # a card of the schedule being dragged (the id of its first roast)


class Card(QFrame):
    """One roast of the schedule."""

    def __init__(self, panel:'SchedulePanel', path:str, item_id:str|None, role:str, tag:str, picked:bool, ids:list[str]|None = None) -> None:
        super().__init__()
        self.panel = panel
        self.path = path
        self.card_id = item_id or 'now'
        self.ids = list(ids or ([item_id] if item_id else []))
        self.setObjectName('card')
        self.setProperty('pot', role if role in {'now', 'next'} else 'later')
        self.setProperty('picked', 'yes' if picked else 'no')
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        box = QVBoxLayout(self)
        box.setContentsMargins(8, 6, 8, 8)
        box.setSpacing(3)
        if tag:
            label = QLabel(tag)
            label.setObjectName('tag')
            box.addWidget(label)
        # the name is what counts here; the parameters are in the right hand panel (tap the card to see them)
        name = QLabel(bean_title(path).replace('_', ' '))   # spaces let a long name wrap
        name.setObjectName('name')
        name.setWordWrap(True)
        name.setToolTip('點一下看這一鍋的資料；順序和鍋數用下面的按鍵調整')
        if item_id is not None:
            line = QHBoxLayout()
            line.setSpacing(6)
            line.addWidget(name, 1)
            if len(ids or [item_id]) > 1 or picked:   # one roast needs no number
                count = QLabel(f'{len(ids or [item_id])} 鍋')
                count.setObjectName('count')
                line.addWidget(count, 0, Qt.AlignmentFlag.AlignBottom)
            box.addLayout(line)
        else:
            box.addWidget(name)
        if not os.path.isfile(path):
            missing = QLabel('找不到檔案')
            missing.setObjectName('sub')
            box.addWidget(missing)
        if picked:
            # tapped: the data of this roast is shown right in the card (tap again to close)
            lines = [bean_subtitle(path).replace('・', '　')]
            lines += [x.strip() for x in panel.summary(path).replace('　', '\n').split('\n') if x.strip()]
            info = QLabel('\n'.join(lines))
            info.setObjectName('info')
            info.setMinimumHeight(len(lines) * 22)   # never squeezed when the list gets long (15px text, one line each)
            box.addWidget(info)


    # a tap shows the data of the roast; pressed and moved, a queued card is dragged to another place of the schedule

    def mousePressEvent(self, event:Any) -> None:
        self._press = event.position().toPoint() if event.button() == Qt.MouseButton.LeftButton else None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event:Any) -> None:
        press = getattr(self, '_press', None)
        if (press is not None and self.card_id != 'now' and event.buttons() & Qt.MouseButton.LeftButton
                and (event.position().toPoint() - press).manhattanLength() >= QApplication.startDragDistance()):
            self._press = None
            data = QMimeData()
            data.setData(CARD_MIME, self.card_id.encode('utf-8'))
            drag = QDrag(self)
            drag.setMimeData(data)
            picture = self.grab()
            drag.setPixmap(picture)
            drag.setHotSpot(press)
            self.panel.dragged_card = self
            self.setVisible(False)   # it is in the hand now; the others close the gap
            try:
                drag.exec(Qt.DropAction.MoveAction)
            finally:
                self.panel.drag_over()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event:Any) -> None:
        if getattr(self, '_press', None) is not None:
            self._press = None
            self.panel.pick(self.path, self.card_id)
        super().mouseReleaseEvent(event)


class SchedulePanel(QDockWidget):
    """Left hand panel: today's roasts as cards, in the order they will be roasted."""

    def __init__(self, aw:'ApplicationWindow', director:RoastDirector) -> None:
        super().__init__('今日排程', aw)
        self.aw = aw
        self.d = director
        self.plan = director.plan
        self.picked:str = ''        # path of the card whose parameters are shown
        self.picked_card:str = ''   # which card that is: the id of its first roast, 'now' for the roast in progress
        self._signature:object = None
        self.setObjectName('fugoSchedulePanel')
        self.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        self.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable | QDockWidget.DockWidgetFeature.DockWidgetFloatable)
        body = QWidget()
        body.setObjectName('fugoScheduleBody')
        body.setStyleSheet(panel_sheet() + CARD_STYLE
            + 'QWidget#fugoScheduleBody { background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #FCFCFA,stop:1 #F3F5F3); }')
        self.setTitleBarWidget(QWidget())   # the panel has its own title
        title = QLabel('今日排程')
        title.setObjectName('panelTitle')
        self.count = QLabel('')
        self.count.setStyleSheet('font-size: 14px; color: #3C4766;')
        self.cards_host = QWidget()
        self.cards_host.setObjectName('fugoCards')
        self.cards_host.setStyleSheet('QWidget#fugoCards { background: transparent; }')
        self.cards = QVBoxLayout(self.cards_host)
        self.cards.setContentsMargins(0, 0, 0, 0)
        self.cards.setSpacing(8)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(self.cards_host)
        add = QPushButton('＋加一鍋')
        add.setToolTip('開啟豆單，選好後按「＋ 加入排程」')
        add.clicked.connect(lambda _=False: fugo_files.open_file_manager(aw))
        again = QPushButton('再一鍋')
        again.setToolTip('點選的那一鍋再排一鍋；沒點選就是現在這鍋')
        again.clicked.connect(self._again)
        row = QHBoxLayout()
        row.setSpacing(6)
        add.setStyleSheet('min-height: 40px; font-size: 15px;')
        again.setStyleSheet('min-height: 40px; font-size: 15px;')
        row.addWidget(add)
        row.addWidget(again)
        self.prepare = QPushButton('準備下一鍋')
        self.prepare.setProperty('kind', 'primary')
        self.prepare.setProperty('edge', 'l')
        self.prepare.setStyleSheet('min-height: 60px; font-size: 24px;')
        self.prepare.setToolTip('存檔 → 重置 → 載入下一鍋的曲線 → 開始監看與記錄 → 送出起始火力／風量／滾筒')
        self.prepare.clicked.connect(lambda _=False: self.d.prepare_next())
        layout = QVBoxLayout(body)
        layout.setContentsMargins(11, 8, 11, 8)
        layout.setSpacing(8)
        layout.addWidget(title)
        layout.addWidget(self.count)
        layout.addWidget(scroll, 1)
        # the keys for the tapped card are down here with the others: the cards themselves only show the name
        tools = QHBoxLayout()
        tools.setSpacing(4)
        self.tools:list[QPushButton] = []
        for text, tip, action in (('↑', '點選的這款往前排', lambda _=False: self._tool('up')),
                ('↓', '點選的這款往後排', lambda _=False: self._tool('down')),
                ('−', '點選的這款少一鍋', lambda _=False: self._tool('less')),
                ('＋', '點選的這款多一鍋', lambda _=False: self._tool('more')),
                ('×', '點選的這款全部從排程拿掉', lambda _=False: self._tool('remove'))):
            b = QPushButton(text)
            b.setObjectName('mini')
            if text == '×':
                b.setProperty('kind', 'danger')
            b.setToolTip(tip)
            b.setAccessibleName(tip)
            b.clicked.connect(action)
            tools.addWidget(b, 1)
            self.tools.append(b)
        layout.addLayout(tools)
        layout.addLayout(row)
        layout.addWidget(self.prepare)
        # no minimum set by hand: one smaller than what the content needs makes the panel overlap the chart
        body.setFixedWidth(194)   # as designed
        self.setWidget(body)
        self.setAcceptDrops(True)   # a curve dragged from the picker is added to the schedule
        # while something is dragged over the list, the cards part and a gap opens where it would go
        self._gap = QFrame()
        self._gap.setStyleSheet('background: #D3F0FA; border: 2px dashed #1B7396; border-radius: 6px;')
        self._gap.setFixedHeight(0)
        self._gap.hide()
        self._gap_at:object = None    # the card the gap is in front of ('end': behind the last)
        self._gap_grow = QVariantAnimation(self)
        self._gap_grow.setDuration(140)
        self._gap_grow.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._gap_grow.valueChanged.connect(lambda v: self._gap.setFixedHeight(int(v)))
        self.dragged_card:Card|None = None
        self._arrive:Any = None       # animation of the card that just landed
        self._corners = corner_frame(body)

    def summary(self, path:str, separator:str = '\n') -> str:
        p = self.plan.params(bean_key(path))
        parts = [f'{name[:1] if name not in ("滾筒",) else "滾筒"} {value}' for name, value in p['start'].items() if value is not None]
        parts.append(f"一爆 {float(p['fc_temp']):g}°" if p['fc_temp'] is not None else '一爆 尚無紀錄')
        text = '　'.join(parts)
        if p['end_temp'] is not None or p['dev_time'] is not None:
            text += separator + ('結束 ' + '／'.join(x for x in (f"{float(p['end_temp']):g}°" if p['end_temp'] is not None else '',
                format_time(p['dev_time']) if p['dev_time'] is not None else '') if x))
        return text

    def brief(self, path:str) -> str:
        """The two values looked at most, short enough for the closed head of the parameters."""
        p = self.plan.params(bean_key(path))
        fc = f"一爆 {float(p['fc_temp']):g}°" if p['fc_temp'] is not None else '一爆 尚無紀錄'
        end = '／'.join(x for x in (f"{float(p['end_temp']):g}°" if p['end_temp'] is not None else '',
            format_time(p['dev_time']) if p['dev_time'] is not None else '') if x)
        return fc + ('　結束 ' + end if end else '')

    def pick(self, path:str, card:str = '') -> None:
        same = self.picked == path and (not card or card == self.picked_card)
        self.picked = '' if same else path
        self.picked_card = '' if same else card
        self._signature = None
        self.refresh()

    # ---- a file tile of the picker dropped here (fugo_files.DragTile)

    GAP_HEIGHT: Final[int] = 40

    def _drop_target(self, event:Any) -> tuple[int|None, Any]:
        """Where a drop lands: the place in the queue (None: at the end) and the card it goes in front of (None:
        behind the last). Above the middle of a card is before it, below is after it."""
        try:
            point = self.cards_host.mapFrom(self, event.position().toPoint())
            queue = [str(i['id']) for i in self.plan.queue()]
            for k in range(self.cards.count()):
                item = self.cards.itemAt(k)
                card = item.widget() if item is not None else None
                if not isinstance(card, Card) or card is self.dragged_card or card.card_id not in queue:
                    continue
                if point.y() < card.geometry().center().y():
                    return queue.index(card.card_id), card
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
        return None, None

    def _open_gap(self, event:Any) -> None:
        """The cards part where the dragged one would go: the gap opens there (and closes where it was before)."""
        _, card = self._drop_target(event)
        at:object = card if card is not None else 'end'
        if at is self._gap_at and self._gap.isVisible():
            return
        self._gap_at = at
        self.cards.removeWidget(self._gap)
        index = self.cards.indexOf(card) if card is not None else -1
        if index < 0:
            index = max(0, self.cards.count() - 1)   # in front of the stretch at the end
        self._gap_grow.stop()
        self._gap.setFixedHeight(0)
        self.cards.insertWidget(index, self._gap)
        self._gap.show()
        self._gap_grow.setStartValue(0)
        self._gap_grow.setEndValue(self.GAP_HEIGHT)
        self._gap_grow.start()

    def _close_gap(self) -> None:
        self._gap_grow.stop()
        self.cards.removeWidget(self._gap)
        self._gap.hide()
        self._gap.setFixedHeight(0)
        self._gap_at = None

    def drag_over(self) -> None:
        """The drag of a card ended (dropped here, elsewhere, or given up): everything back in place."""
        self._close_gap()
        if self.dragged_card is not None:
            try:
                self.dragged_card.setVisible(True)
            except RuntimeError:
                pass   # the list was rebuilt meanwhile
            self.dragged_card = None
        self._drop_hint(False)

    def _land(self, item_id:str) -> None:
        """The card holding this roast fades in where it was put."""
        try:
            for k in range(self.cards.count()):
                item = self.cards.itemAt(k)
                card = item.widget() if item is not None else None
                if isinstance(card, Card) and item_id in card.ids:
                    effect = QGraphicsOpacityEffect(card)
                    card.setGraphicsEffect(effect)
                    fade = QPropertyAnimation(effect, b'opacity', card)
                    fade.setDuration(320)
                    fade.setStartValue(0.0)
                    fade.setEndValue(1.0)
                    fade.setEasingCurve(QEasingCurve.Type.OutCubic)
                    fade.finished.connect(lambda c=card: c.setGraphicsEffect(None))
                    self._arrive = fade
                    fade.start()
                    return
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)

    def _drop_hint(self, on:bool) -> None:
        if on != bool(self.property('dropping')):
            self.setProperty('dropping', on)
            self.refresh()   # the count line shows the hint

    @staticmethod
    def _dragged(mime:Any) -> tuple[str, str]:
        """What a drag carries: ('curve', path) from the picker, ('card', id) from this list, else ('', '')."""
        path = fugo_files.dropped_curve(mime)
        if path:
            return 'curve', path
        try:
            if mime is not None and mime.hasFormat(CARD_MIME):
                return 'card', bytes(mime.data(CARD_MIME)).decode('utf-8')
        except Exception: # pylint: disable=broad-except
            pass
        return '', ''

    def dragEnterEvent(self, event:Any) -> None:
        if self._dragged(event.mimeData())[0]:
            event.acceptProposedAction()
            self._drop_hint(True)
            self._open_gap(event)
        else:
            event.ignore()

    def dragMoveEvent(self, event:Any) -> None:
        if self._dragged(event.mimeData())[0]:
            event.acceptProposedAction()
            self._open_gap(event)
        else:
            event.ignore()

    def dragLeaveEvent(self, event:Any) -> None:
        self._close_gap()
        self._drop_hint(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event:Any) -> None:
        kind, what = self._dragged(event.mimeData())
        if not kind:
            event.ignore()
            return
        position = self._drop_target(event)[0]
        self._close_gap()
        if kind == 'curve':
            landed = str(self.plan.add(what, position)['id'])
            self.aw.sendmessage(f'已加入排程：{bean_title(what)}')
        else:
            self.plan.move_group_to(what, position)
            landed = what
        event.acceptProposedAction()
        self.dragged_card = None
        self.setProperty('dropping', False)
        self._signature = None
        self.refresh()
        self._land(landed)

    def picked_group(self) -> dict[str, Any]|None:
        """The group of queued roasts the tapped card stands for (None: nothing tapped, or the roast in progress)."""
        return next((g for g in self.plan.groups() if self.picked_card in g['ids']), None)

    def _tool(self, what:str) -> None:
        group = self.picked_group()
        if group is None:
            return
        first, last = str(group['ids'][0]), str(group['ids'][-1])
        if what == 'up':
            self.plan.move_group(first, -1)
        elif what == 'down':
            self.plan.move_group(first, 1)
        elif what == 'more':
            self.plan.duplicate(last)
        elif what == 'less':
            self.plan.remove(last)
            if len(group['ids']) > 1 and self.picked_card == last:
                self.picked_card = first
        elif what == 'remove':
            self.plan.remove_group(first)
        if self.picked_group() is None:   # the card is gone
            self.picked = ''
            self.picked_card = ''
        self._signature = None
        self.refresh()

    def move(self, item_id:str, delta:int) -> None:
        self.plan.move_group(item_id, delta)
        self.refresh()

    def one_more(self, item_id:str) -> None:
        self.plan.duplicate(item_id)
        self.refresh()

    def remove_all(self, item_id:str) -> None:
        self.plan.remove_group(item_id)
        self.refresh()

    def remove(self, item_id:str) -> None:
        self.plan.remove(item_id)
        self.refresh()

    def _again(self) -> None:
        picked = next((i['id'] for i in self.plan.queue() if i['path'] == self.picked), None)
        if self.plan.duplicate(picked) is None:
            path = self.d.current_path()
            if path:
                self.plan.add(path)
            else:
                QMessageBox.information(self.aw, '同一款再一鍋', '還沒有可以複製的鍋次，請先按「＋ 加一鍋」。')
        self.refresh()

    def shown_path(self) -> str:
        """The curve whose parameters are shown: the card picked, else the roast in progress, else the next one."""
        if self.picked:
            return self.picked
        current = self.d.current_path()
        if current:
            return current
        queue = self.plan.queue()
        return str(queue[0]['path']) if queue else ''

    def refresh(self) -> None:
        try:
            queue = self.plan.queue()
            current = self.plan.current()
            for entry in queue + ([current] if current else []):
                self.d.adopt_params(str(entry['path']))
            keys = {bean_key(str(i['path'])) for i in queue} | ({bean_key(str(current['path']))} if current else set())
            signature = (tuple((i['id'], i['path']) for i in queue), None if current is None else current['id'], self.picked, self.picked_card,
                tuple(sorted((k, str(self.plan.data['beans'].get(k))) for k in keys)))
            if signature != self._signature:
                self._signature = signature
                while self.cards.count():
                    entry = self.cards.takeAt(0)
                    widget = entry.widget() if entry is not None else None
                    if widget is self._gap:
                        widget.hide()   # kept: it is put back when something is dragged over the list
                        self._gap_at = None
                    elif widget is not None:
                        widget.hide()
                        widget.setParent(None)
                        widget.deleteLater()
                if current is not None:
                    self.cards.addWidget(Card(self, str(current['path']), None, 'now', '現在這鍋',
                        self.picked == current['path'] and self.picked_card in {'', 'now'}))
                for k, group in enumerate(self.plan.groups()):
                    self.cards.addWidget(Card(self, str(group['path']), str(group['ids'][0]), 'next' if k == 0 else '',
                        '下一鍋' if k == 0 else '',
                        self.picked == group['path'] and self.picked_card in {'', *group['ids']}, list(group['ids'])))
                if current is None and not queue:
                    hint = QLabel('還沒有排程。\n按「＋ 加一鍋」從豆單選，\n選好後按「＋ 加入排程」。')
                    hint.setStyleSheet(f'color: {INK_MUTED}; font-size: 13px;')
                    self.cards.addWidget(hint)
                self.cards.addStretch(1)
            usable = self.picked_group() is not None
            for b in self.tools:
                b.setEnabled(usable)
            done = self.plan.done_today()
            if self.property('dropping'):
                self.count.setText('放開就插在空格的位置')
                self.count.setStyleSheet('font-size: 15px; font-weight: 700; color: #14658A;')
            else:
                self.count.setText(f'今天已完成 {done} 鍋　還有 {len(queue)} 鍋')
                self.count.setStyleSheet('font-size: 14px; color: #3C4766;')
            self.prepare.setEnabled(bool(queue) and not self.d.preparing)
            self.prepare.setText('準備中…' if self.d.preparing else '準備下一鍋')
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)


class BeanParams(QWidget):
    """Parameters of one bean, shown in the right hand panel above the set points. Closed it is one line."""

    def __init__(self, aw:'ApplicationWindow', director:RoastDirector, schedule:SchedulePanel, playback_panel:Any) -> None:
        super().__init__()
        self.aw = aw
        self.d = director
        self.plan = director.plan
        self.schedule = schedule
        self.playback_panel = playback_panel
        self.key:str = ''
        self._built:object = None
        self._loading:bool = False
        self._start_spins:dict[str, QSpinBox] = {}
        self.head = QPushButton('')
        self.head.setStyleSheet('font-size: 14px; min-height: 44px; padding: 0 4px;')
        self.head.clicked.connect(self._toggle)
        self.form = QFrame()
        self.form.setObjectName('fugoBeanForm')
        self.form.setStyleSheet('QFrame#fugoBeanForm { background: #FFFFFF; border: 1px solid #BFC6CC; border-radius: 6px; }'
            'QLabel { font-size: 14px; }'
            'QLabel#sec { color: #14658A; font-size: 13px; font-weight: 700; }'
            'QSpinBox, QDoubleSpinBox { ' + WELL + ' font-size: 18px; min-height: 30px; min-width: 76px; }'
            'QPushButton#step { min-width: 38px; max-width: 38px; min-height: 30px; font-size: 20px; }')
        self.grid = QGridLayout(self.form)
        self.grid.setContentsMargins(10, 8, 10, 8)
        self.grid.setHorizontalSpacing(5)
        self.grid.setVerticalSpacing(4)
        self.grid.setColumnStretch(0, 1)
        self.form.setVisible(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(self.head)
        layout.addWidget(self.form)

    def _toggle(self) -> None:
        self.form.setVisible(not self.form.isVisible())
        self.playback_panel.suppress_setpoints = False   # the panel scrolls: the list of set points stays below
        self.refresh()

    def _section(self, row:int, text:str) -> int:
        label = QLabel(text)
        label.setObjectName('sec')
        self.grid.addWidget(label, row, 0, 1, 4)
        return row + 1

    def _row(self, row:int, text:str, spin:Any, step:float) -> int:
        spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        spin.setKeyboardTracking(False)
        spin.setAccessibleName(text)
        minus = step_button('−', f'{text} 減')
        plus = step_button('+', f'{text} 加')
        minus.clicked.connect(lambda _=False: spin.setValue(spin.value() - step))
        plus.clicked.connect(lambda _=False: spin.setValue(spin.value() + step))
        self.grid.addWidget(QLabel(text), row, 0)
        self.grid.addWidget(minus, row, 1)
        self.grid.addWidget(spin, row, 2)
        self.grid.addWidget(plus, row, 3)
        return row + 1

    def _set(self, name:str, value:Any) -> None:
        if not self._loading and self.key:
            self.plan.set_param(self.key, name, value)

    def _set_start(self, event_name:str, spin:QSpinBox) -> None:
        if not self._loading and self.key:
            self.plan.set_start(self.key, event_name, None if spin.value() == spin.minimum() else spin.value())

    def _build(self, sliders:tuple[tuple[str, int, int], ...]) -> None:
        while self.grid.count():
            entry = self.grid.takeAt(0)
            widget = entry.widget() if entry is not None else None
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self._start_spins = {}
        row = self._section(0, '起始設定（按「準備下一鍋」時送出）')
        for name, vmin, vmax in sliders:
            spin = QSpinBox()
            spin.setRange(vmin - 1, vmax)
            spin.setSpecialValueText('不送')     # the value below the minimum: this one is left alone
            spin.valueChanged.connect(lambda _v, n=name, s=spin: self._set_start(n, s))
            row = self._row(row, name, spin, 5)
            self._start_spins[name] = spin
        row = self._section(row, '一爆（到溫度自動標記；你自己按會更新這個溫度）')
        self.fc_temp = QDoubleSpinBox()
        self.fc_temp.setRange(0, 300)
        self.fc_temp.setDecimals(1)
        self.fc_temp.setSuffix('°')
        self.fc_temp.setSpecialValueText('未設')
        self.fc_temp.valueChanged.connect(lambda v: self._set('fc_temp', None if v <= 0 else round(v, 1)))
        row = self._row(row, '一爆溫度', self.fc_temp, 0.5)
        self.fc_auto = QCheckBox('到溫度自動標一爆')
        self.fc_auto.toggled.connect(lambda on: self._set('fc_auto', bool(on)))
        self.fc_time = QLabel('')
        self.fc_time.setStyleSheet(f'font-size: 12px; color: {INK_MUTED};')
        self.grid.addWidget(self.fc_auto, row, 0)
        self.grid.addWidget(self.fc_time, row, 1, 1, 3, Qt.AlignmentFlag.AlignRight)
        row = self._section(row + 1, '結束判斷')
        self.end_temp = QDoubleSpinBox()
        self.end_temp.setRange(0, 300)
        self.end_temp.setDecimals(1)
        self.end_temp.setSuffix('°')
        self.end_temp.setSpecialValueText('未設')
        self.end_temp.valueChanged.connect(lambda v: self._set('end_temp', None if v <= 0 else round(v, 1)))
        row = self._row(row, '目標下豆溫', self.end_temp, 0.5)
        self.dev_time = QSpinBox()
        self.dev_time.setRange(0, 900)
        self.dev_time.setSuffix(' 秒')
        self.dev_time.setSpecialValueText('未設')
        self.dev_time.valueChanged.connect(lambda v: self._set('dev_time', None if v <= 0 else int(v)))
        row = self._row(row, '一爆後目標時間', self.dev_time, 5)
        self.tolerance = QDoubleSpinBox()
        self.tolerance.setRange(0, 10)
        self.tolerance.setDecimals(1)
        self.tolerance.setSuffix('°')
        self.tolerance.valueChanged.connect(lambda v: self._set('tolerance', round(v, 1)))
        row = self._row(row, '溫度先到：容許超過', self.tolerance, 0.5)
        self.compensation = QSpinBox()
        self.compensation.setRange(0, 120)
        self.compensation.setSuffix(' 秒')
        self.compensation.valueChanged.connect(lambda v: self._set('compensation', int(v)))
        self._row(row, '時間先到：最多補償', self.compensation, 5)

    def refresh(self) -> None:
        try:
            aw = self.aw
            path = self.schedule.shown_path()
            if path:
                self.d.adopt_params(path)
            self.key = bean_key(path) if path else ''
            self.setVisible(bool(self.key))
            if not self.key:
                return
            p = self.plan.params(self.key)
            arrow = '▾' if self.form.isVisible() else '▸'
            name = self.head.fontMetrics().elidedText(bean_title(path), Qt.TextElideMode.ElideMiddle, max(80, self.head.width() - 110))
            self.head.setText(f'{arrow}　{name} 的參數\n{self.schedule.brief(path)}')
            self.head.setToolTip(self.schedule.summary(path))
            if not self.form.isVisible():
                return
            sliders = tuple((aw.qmc.etypesf(n), int(aw.eventslidermin[n]), int(aw.eventslidermax[n]))
                for n in range(4) if aw.eventslidervisibilities[n])
            if sliders != self._built:
                self._built = sliders
                self._build(sliders)
            self._loading = True
            try:
                for name, spin in self._start_spins.items():
                    value = p['start'].get(name)
                    self._show(spin, spin.minimum() if value is None else int(value))
                self._show(self.fc_temp, 0 if p['fc_temp'] is None else float(p['fc_temp']))
                self._show(self.end_temp, 0 if p['end_temp'] is None else float(p['end_temp']))
                self._show(self.dev_time, 0 if p['dev_time'] is None else int(p['dev_time']))
                self._show(self.tolerance, float(p['tolerance']))
                self._show(self.compensation, int(p['compensation']))
                if self.fc_auto.isChecked() != bool(p['fc_auto']):
                    self.fc_auto.setChecked(bool(p['fc_auto']))
                self.fc_time.setText('' if p['fc_time'] is None else f"上次一爆 {format_time(p['fc_time'])}")
            finally:
                self._loading = False
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)

    @staticmethod
    def _show(spin:Any, value:float) -> None:
        if not spin.hasFocus() and abs(spin.value() - value) > 1e-6:
            spin.setValue(value)


class EndStrip(QFrame):
    """Above the chart while roasting: first crack, time since, the targets and what the end-of-roast rule says.
    Laid out as designed: three readings (two with a bar that fills towards the target) and the state at the right."""

    MODES: Final[dict[str, str]] = {IDLE: 'idle', RUNNING: 'count', WAIT_TIME: 'wait', WAIT_TEMP: 'warn', FINISH: 'drop'}

    def __init__(self, aw:'ApplicationWindow', director:RoastDirector) -> None:
        super().__init__()
        self.aw = aw
        self.d = director
        self.on_drop:Any = None   # called with True/False when the end of the roast is reached / over
        self.setObjectName('strip')
        self.setStyleSheet(theme() + 'QLabel { background: transparent; }'
            'QFrame#strip QLabel#status { font-size: 24px; }'
            'QFrame#strip QLabel#status[mode="drop"] { font-size: 56px; }')
        self.setFixedHeight(100)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(24)
        self.values:list[QLabel] = []
        self.captions:list[QLabel] = []
        self.bars:list[QProgressBar|None] = []
        self.note = QLabel('')
        for i in range(3):
            box = QVBoxLayout()
            box.setSpacing(2)
            caption = QLabel('')
            value = QLabel('')
            value.setProperty('role', 'num')
            box.addStretch(1)
            box.addWidget(caption)
            box.addWidget(value)
            if i == 0:
                box.addWidget(self.note)
                self.bars.append(None)
            else:
                bar = QProgressBar()
                bar.setRange(0, 100)
                bar.setTextVisible(False)
                box.addWidget(bar)
                self.bars.append(bar)
            box.addStretch(1)
            row.addLayout(box, 1)
            self.captions.append(caption)
            self.values.append(value)
        self.status = QLabel('')
        self.status.setObjectName('status')
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status.setFixedHeight(96)
        row.addWidget(self.status)
        self.quiet = QPushButton('關掉聲音')
        self.quiet.setProperty('kind', 'danger')
        self.quiet.setProperty('edge', 'm')
        self.quiet.setFixedSize(104, 52)
        self.quiet.setStyleSheet('font-size: 18px;')
        self.quiet.clicked.connect(lambda _=False: self.d.silence())
        row.addWidget(self.quiet)
        self.setVisible(False)

    def _drop(self, on:bool) -> None:
        if callable(self.on_drop):
            self.on_drop(on)

    @staticmethod
    def _percent(value:float|None, target:Any, start:float = 0.0) -> int:
        try:
            if value is None or target is None or float(target) <= start:
                return 0
            return max(0, min(100, int(round(100 * (value - start) / (float(target) - start)))))
        except Exception: # pylint: disable=broad-except
            return 0

    def refresh(self) -> None:
        try:
            d = self.d
            key = d.current_key()
            if not d.roasting() or not key or self.aw.qmc.timeindex[6] > 0:
                self.setVisible(False)
                self._drop(False)
                return
            p = d.plan.params(key)
            if p['fc_temp'] is None and p['end_temp'] is None and p['dev_time'] is None:
                self.setVisible(False)
                self._drop(False)
                return
            self.setVisible(True)
            fc = d.first_crack()
            dev = d.development()
            bt = d.bt()
            drop = d.state == FINISH
            self.captions[0].setText('一爆')
            self.values[0].setText(f'{fc[0]:.1f}° {format_time(fc[1])}' if fc is not None else
                ('--' if p['fc_temp'] is None else f"{float(p['fc_temp']):.1f}°"))
            self.note.setText('已標記' if fc is not None else ('到這個溫度自動標記' if p['fc_auto'] else '預計，請手動按一爆'))
            self.captions[1].setText('一爆後' + ('' if p['dev_time'] is None else f"　目標 {format_time(p['dev_time'])}"))
            self.values[1].setText('--:--' if dev is None else format_time(dev))
            self.captions[2].setText('豆溫' + ('' if p['end_temp'] is None else f"　目標 {float(p['end_temp']):.1f}°"))
            self.values[2].setText('--' if bt is None else f'{bt:.1f}°')
            bars = (self._percent(dev, p['dev_time']),
                # the bean temperature bar runs from first crack to the target
                self._percent(bt, p['end_temp'], fc[0] - 0.1 if fc is not None else 0.0))
            for bar, value in zip(self.bars[1:], bars, strict=True):
                if bar is not None:
                    if bar.value() != value:
                        bar.setValue(value)
                    set_props(bar, drop=drop)
            left = '' if d.left is None else f' {format_time(d.left)}'
            text = {
                IDLE: '等一爆',
                RUNNING: '一爆後還要' + left,
                WAIT_TIME: '溫度到了\n等時間' + left,
                WAIT_TEMP: '時間到了\n等溫度 最多' + left,
                FINISH: '下豆！',
            }[d.state]
            self.status.setText(text)
            self.status.setFixedWidth(220 if drop else 320)
            set_props(self.status, mode=self.MODES[d.state])
            if set_props(self, drop=drop):
                # the labels inside take their colour from the state of the strip
                for label in [*self.captions, *self.values, self.note]:
                    style = label.style()
                    if style is not None:
                        style.unpolish(label)
                        style.polish(label)
            self.quiet.setVisible(drop and not d.silenced)
            self._drop(drop)
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)


_keep:list[Any] = [] # module level references keep the widgets and the timer alive

def install_schedule(aw:'ApplicationWindow', playback_panel:Any) -> SchedulePanel|None:
    try:
        fugo_files.ensure_autosave(aw)
        for wait in (3000, 15000):   # again once Artisan has read its own settings
            QTimer.singleShot(wait, lambda: fugo_files.ensure_autosave(aw))
        plan = RoastPlan(os.path.join(getDataDirectory(), PLAN_FILENAME))
        director = RoastDirector(aw, plan)
        panel = SchedulePanel(aw, director)
        aw.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, panel)
        params = BeanParams(aw, director, panel, playback_panel)
        body = playback_panel.body_layout
        body.insertWidget(max(0, body.indexOf(playback_panel.setpoints)), params)
        strip = EndStrip(aw, director)
        item = aw.midlayout.itemAt(0)
        chart_column = item.layout() if item is not None else None
        if isinstance(chart_column, QBoxLayout):
            chart_column.insertWidget(0, strip)   # above the chart
        # the designed four-corner frame is laid over Artisan's chart; it turns red when it is time to drop
        chart_frame = corner_frame(aw.qmc.fig.canvas, 'chart')
        chart_frame.setStyleSheet(theme())
        strip.on_drop = lambda on: set_props(chart_frame, drop=on)

        def add(path:str) -> None:
            plan.add(path)
            panel.refresh()
        fugo_files.queue_hook = add

        def copied(source:str, target:str) -> None:
            plan.inherit(bean_key(target), bean_key(source))
            plan.attach(target)
        fugo_playback.saved_copy_hook = copied

        def keep_clear() -> None:
            # Artisan draws its docks without a gap (negative separator margin), which lets a dock on the left
            # cover the left edge of the chart area: the centre gets that much margin
            central = aw.centralWidget()
            if central is None:
                return
            overlap = 0
            if panel.isVisible() and not panel.isFloating() and aw.dockWidgetArea(panel) == Qt.DockWidgetArea.LeftDockWidgetArea:
                overlap = max(0, min(40, panel.geometry().right() + 1 - central.geometry().x()))
            margins = central.contentsMargins()
            if margins.left() != overlap:
                central.setContentsMargins(overlap, margins.top(), margins.right(), margins.bottom())

        def tick() -> None:
            keep_clear()
            director.tick()
            panel.refresh()
            params.refresh()
            strip.refresh()
        timer = QTimer(aw)
        timer.setInterval(REFRESH_MS)
        timer.timeout.connect(tick)
        timer.start()
        _keep.extend([plan, director, panel, params, strip, timer, chart_frame])
        tick()
        return panel
    except Exception as e: # pylint: disable=broad-except
        _log.exception(e)
        return None
