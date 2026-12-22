#
# ABOUT
# FUGO CAFFE modification of Artisan (Coffed 5kg): roaster disconnect watchdog
#
# While sampling (after ON), if no new temperature reading arrived from the
# machine for TIMEOUT seconds, a full-screen red alarm is shown and an alarm
# sound loops. The alarm NEVER closes by itself, also not if the connection
# comes back; the operator has to press the confirm button.
# Nothing is sent to the machine by this module (no automatic power change).
#
# Integration points in the original Artisan code (keep these on upstream merges):
#   artisanlib/main.py      install_disconnect_watchdog(appWindow) right after the ApplicationWindow is created
#   artisanlib/santoker.py  Santoker._last_temp_time / getLastTempTime(), set in register_reading()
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
import math
import os
import struct
import sys
import tempfile
import time
import wave
from typing import Final, TYPE_CHECKING

from PyQt6.QtCore import QObject, QTimer, Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import QApplication, QDialog, QLabel, QPushButton, QVBoxLayout

if TYPE_CHECKING:
    from PyQt6.QtGui import QCloseEvent # pylint: disable=unused-import
    from artisanlib.main import ApplicationWindow # pylint: disable=unused-import

_log: Final[logging.Logger] = logging.getLogger(__name__)

TIMEOUT: Final[float] = 5.0            # seconds without a new temperature reading => disconnected
CHECK_INTERVAL_MS: Final[int] = 250    # watchdog period
SANTOKER_DEVICE_ID: Final[int] = 134   # main device "Santoker BT/ET" (used by the Coffed machine setup)
TEST_SHORTCUT: Final[str] = 'Ctrl+Shift+D' # simulate a lost connection (toggle), to test with the simulator

DANGER: Final[str] = '#A63A3A'         # FUGO status colour "danger"
HAN_FONT: Final[str] = '"Noto Sans TC", "Microsoft JhengHei", sans-serif'
MONO_FONT: Final[str] = '"IBM Plex Mono", Consolas, monospace'


def stale_seconds(now:float, last_data:float, on_since:float) -> float:
    """Seconds without data: counted from the last reading, or from ON if none arrived since ON."""
    return now - max(last_data, on_since)


class AlarmSound:
    """Loud alarm tone looping until stop(). Windows: winsound loop; elsewhere: repeated system beep."""

    def __init__(self, parent:QObject) -> None:
        self._beep_timer = QTimer(parent)
        self._beep_timer.setInterval(600)
        self._beep_timer.timeout.connect(QApplication.beep)
        self._wav_path:str|None = None

    @staticmethod
    def _write_wav(path:str) -> None:
        rate = 44100
        frames = bytearray()
        # two-tone siren, square wave at near full scale so it is as loud as the system volume allows
        for freq in (960.0, 720.0):
            for i in range(int(rate * 0.35)):
                v = 30000 if math.sin(2 * math.pi * freq * i / rate) >= 0 else -30000
                frames += struct.pack('<h', v)
        with wave.open(path, 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(bytes(frames))

    def start(self) -> None:
        if sys.platform.startswith('win'):
            try:
                import winsound # pylint: disable=import-error
                if self._wav_path is None or not os.path.exists(self._wav_path):
                    self._wav_path = os.path.join(tempfile.gettempdir(), 'fugo_artisan_disconnect_alarm.wav')
                    self._write_wav(self._wav_path)
                winsound.PlaySound(self._wav_path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_LOOP | winsound.SND_NODEFAULT)
                return
            except Exception as e: # pylint: disable=broad-except
                _log.exception(e)
        QApplication.beep()
        self._beep_timer.start()

    def stop(self) -> None:
        self._beep_timer.stop()
        if sys.platform.startswith('win'):
            try:
                import winsound # pylint: disable=import-error
                winsound.PlaySound(None, winsound.SND_PURGE)
            except Exception as e: # pylint: disable=broad-except
                _log.exception(e)


class DisconnectAlarmDialog(QDialog):
    """Full-screen red alarm. Closes only via the confirm button (Esc, Alt+F4 and the window close are ignored)."""

    def __init__(self, parent:'ApplicationWindow') -> None:
        super().__init__(parent)
        self._confirmed = False
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.setStyleSheet(
            'QDialog { background: #C4202E; }'   # as designed (fugo_brand/fugo_theme.qss, QWidget#alarm)
            f'QLabel {{ color: #FFFFFF; background: transparent; font-family: {HAN_FONT}; }}'
            'QPushButton { color: #A3192A; background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #FFFFFF,stop:0.5 #F4F5F3,stop:1 #DDE1E1);'
            ' border-style: solid; border-color: #FFFFFF #B3BAC2 #98A1AE #B3BAC2; border-width: 1px 1px 8px 1px; border-radius: 10px;'
            f' font-family: {HAN_FONT}; font-size: 52px; font-weight: 900; padding: 20px 120px; }}'
            'QPushButton:pressed { margin-top: 5px; border-bottom-width: 3px; }')

        self.title = QLabel('與烘豆機連線中斷')
        self.title.setStyleSheet('font-size: 110px; font-weight: 900;')
        self.seconds = QLabel('')
        self.seconds.setStyleSheet(f'font-size: 120px; font-weight: 500; font-family: {MONO_FONT};')
        self.status = QLabel('')
        self.status.setStyleSheet('font-size: 36px; font-weight: 700;')
        self.info = QLabel('機器停在最後送出的火力、風力。\n請到機器前確認狀況，必要時直接在機器上操作。')
        self.info.setStyleSheet('font-size: 26px;')
        self.button = QPushButton('確認')
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.clicked.connect(self.confirm)
        self.note = QLabel('警報音持續中，按確認才會停。連線恢復後，這個畫面也不會自動關閉。')
        self.note.setStyleSheet('font-size: 22px;')

        layout = QVBoxLayout(self)
        layout.setContentsMargins(48, 48, 48, 48)
        layout.setSpacing(28)
        layout.addStretch(1)
        for w in (self.title, self.status, self.seconds, self.info):
            w.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(w)
        layout.addSpacing(12)
        layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignCenter)
        self.note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.note)
        layout.addStretch(1)

    def update_state(self, seconds_down:int, restored:bool) -> None:
        self.seconds.setText(f'{seconds_down} 秒')
        self.status.setText('連線已恢復，共中斷' if restored else '已斷線')

    def confirm(self) -> None:
        self._confirmed = True
        self.accept()

    def reject(self) -> None: # Esc must not dismiss the alarm
        if self._confirmed:
            super().reject()

    def closeEvent(self, event:'QCloseEvent|None') -> None: # Alt+F4 must not dismiss the alarm
        if event is not None:
            if self._confirmed:
                event.accept()
            else:
                event.ignore()


class DisconnectWatchdog(QObject):

    def __init__(self, aw:'ApplicationWindow') -> None:
        super().__init__(aw)
        self.aw = aw
        self._was_on:bool = False
        self._on_since:float = 0.0         # time.monotonic() of the last ON
        self._generic_last_ok:float = 0.0  # last time a non-Santoker device delivered a valid BT or ET
        self._down_since:float = 0.0       # reference the down-seconds are counted from while the alarm is open
        self._down_total:int = 0           # frozen number of seconds once the connection is back
        self._restored:bool = False
        self._armed:bool = True            # False after confirm until fresh data arrives again
        self._test_stall_since:float|None = None
        self._dialog:DisconnectAlarmDialog|None = None
        self._sound = AlarmSound(self)
        self._timer = QTimer(self)
        self._timer.setInterval(CHECK_INTERVAL_MS)
        self._timer.timeout.connect(self.check)
        self._timer.start()
        self._shortcut = QShortcut(QKeySequence(TEST_SHORTCUT), aw)
        self._shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self._shortcut.activated.connect(self.toggle_test_stall)

    # -- data age ------------------------------------------------------------

    def _last_data_time(self, now:float) -> float:
        """time.monotonic() of the newest temperature data from the machine."""
        if self._test_stall_since is not None:
            return self._test_stall_since
        aw = self.aw
        if aw.simulator is not None:
            return now
        qmc = aw.qmc
        if qmc.device == SANTOKER_DEVICE_ID:
            santoker = aw.santoker
            return 0.0 if santoker is None else santoker.getLastTempTime()
        # other devices: both BT and ET reading -1 (Artisan's error value) counts as no data
        try:
            bt = qmc.temp2 if qmc.flagstart else qmc.on_temp2
            et = qmc.temp1 if qmc.flagstart else qmc.on_temp1
            if not bt or not et or bt[-1] != -1 or et[-1] != -1:
                self._generic_last_ok = now
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
            self._generic_last_ok = now
        return self._generic_last_ok

    # -- watchdog ------------------------------------------------------------

    def check(self) -> None:
        try:
            now = time.monotonic()
            on = bool(self.aw.qmc.flagon)
            if on and not self._was_on:
                self._on_since = now
                self._generic_last_ok = now
                self._armed = True
            self._was_on = on
            if not on:
                self._test_stall_since = None
                if self._dialog is None:
                    return
            stale = stale_seconds(now, self._last_data_time(now), self._on_since) if on else 0.0
            if self._dialog is not None:
                # alarm is open: keep counting, or freeze the counter once data flows again
                if on and stale >= TIMEOUT:
                    self._restored = False
                    self._down_total = int(now - self._down_since)
                elif not self._restored:
                    self._restored = True
                self._dialog.update_state(self._down_total, self._restored)
            elif stale >= TIMEOUT:
                if self._armed:
                    self._raise_alarm(now, stale)
            elif not self._armed and stale < 1.0:
                self._armed = True # fresh data after a confirmed alarm: watch again
                self.aw.sendmessage('與烘豆機連線已恢復')
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)

    def _raise_alarm(self, now:float, stale:float) -> None:
        _log.warning('roaster connection lost: no temperature data for %.1fs', stale)
        self._down_since = now - stale
        self._down_total = int(stale)
        self._restored = False
        self.aw.sendmessage('與烘豆機連線中斷')
        self._sound.start()
        dialog = DisconnectAlarmDialog(self.aw)
        dialog.update_state(self._down_total, False)
        dialog.finished.connect(self._confirmed)
        self._dialog = dialog
        screen = self.aw.screen()
        if screen is not None:
            dialog.setGeometry(screen.geometry())
        dialog.showFullScreen()
        dialog.raise_()
        dialog.activateWindow()
        dialog.button.setFocus()

    def _confirmed(self, _result:int = 0) -> None:
        self._sound.stop()
        restored = self._restored
        if self._dialog is not None:
            self._dialog.deleteLater()
            self._dialog = None
        self._armed = False # re-armed by check() as soon as fresh data arrives
        _log.warning('disconnect alarm confirmed after %ss (connection restored: %s)', self._down_total, restored)
        if not restored:
            self.aw.sendmessage('已確認斷線警報，目前仍未收到烘豆機資料')

    # -- test ----------------------------------------------------------------

    def toggle_test_stall(self) -> None:
        """Ctrl+Shift+D: pretend the machine went silent (press again to pretend it is back)."""
        if not self.aw.qmc.flagon:
            self.aw.sendmessage('斷線警報測試：請先按 ON 開始取樣')
            return
        if self._test_stall_since is None:
            self._test_stall_since = time.monotonic()
            self.aw.sendmessage(f'斷線警報測試：模擬斷線，{int(TIMEOUT)} 秒後應出現警報（再按一次 {TEST_SHORTCUT} 模擬恢復連線）')
        else:
            self._test_stall_since = None
            self._generic_last_ok = time.monotonic()
            self.aw.sendmessage('斷線警報測試：模擬連線恢復')


_watchdog:DisconnectWatchdog|None = None # module level reference keeps the watchdog alive

def install_disconnect_watchdog(aw:'ApplicationWindow') -> DisconnectWatchdog:
    global _watchdog # pylint: disable=global-statement
    _watchdog = DisconnectWatchdog(aw)
    return _watchdog
