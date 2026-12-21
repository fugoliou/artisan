# FUGO: tests of the roaster disconnect watchdog (artisanlib/fugo_disconnect.py)

import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from types import SimpleNamespace
from typing import Any

import pytest
from PyQt6.QtWidgets import QApplication, QMainWindow

from artisanlib import fugo_disconnect
from artisanlib.fugo_disconnect import DisconnectWatchdog, TIMEOUT, SANTOKER_DEVICE_ID, stale_seconds
from artisanlib.santoker import Santoker


class FakeWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.messages:list[str] = []
        self.simulator:Any = None
        self.santoker:Any = SimpleNamespace(last=0.0, getLastTempTime=lambda : self.santoker.last)
        self.qmc = SimpleNamespace(flagon=False, flagstart=False, device=SANTOKER_DEVICE_ID,
                temp1=[], temp2=[], on_temp1=[], on_temp2=[])
    def sendmessage(self, message:str, _append:bool = True, _style:str|None = None) -> None:
        self.messages.append(message)


@pytest.fixture
def env(monkeypatch:pytest.MonkeyPatch) -> Any:
    app = QApplication.instance() or QApplication([])
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(fugo_disconnect.time, 'monotonic', lambda : clock.now)
    aw = FakeWindow()
    wd = DisconnectWatchdog(aw) # type:ignore[arg-type]
    wd._timer.stop() # the tests drive check() by hand
    sounds:list[str] = []
    monkeypatch.setattr(wd._sound, 'start', lambda : sounds.append('start'))
    monkeypatch.setattr(wd._sound, 'stop', lambda : sounds.append('stop'))
    def tick(seconds:float = 0.0, data:bool = False) -> None:
        clock.now += seconds
        if data:
            aw.santoker.last = clock.now
        wd.check()
        app.processEvents()
    yield SimpleNamespace(aw=aw, wd=wd, clock=clock, tick=tick, sounds=sounds, app=app)
    if wd._dialog is not None:
        wd._dialog.confirm()
    aw.deleteLater()


def test_stale_seconds() -> None:
    assert stale_seconds(110, 104, 100) == 6
    assert stale_seconds(110, 0, 100) == 10 # no reading since ON: counted from ON

def test_no_alarm_while_off(env:Any) -> None:
    env.tick(60)
    assert env.wd._dialog is None

def test_no_alarm_while_data_flows(env:Any) -> None:
    env.aw.qmc.flagon = True
    for _ in range(30):
        env.tick(1, data=True)
    assert env.wd._dialog is None

def test_alarm_after_timeout_and_stays_until_confirmed(env:Any) -> None:
    env.aw.qmc.flagon = True
    env.tick(0)
    env.tick(1, data=True)
    env.tick(TIMEOUT - 0.5)
    assert env.wd._dialog is None # 4.5s without data: not yet
    env.tick(0.5)
    dialog = env.wd._dialog
    assert dialog is not None and dialog.isVisible()
    assert env.sounds == ['start']
    assert dialog.title.text() == '與烘豆機連線中斷'
    env.tick(7)
    assert dialog.seconds.text() == '12 秒' and dialog.status.text() == '已斷線'
    # the connection comes back: the alarm stays open and keeps sounding, the counter freezes
    env.tick(1, data=True)
    env.tick(1, data=True)
    assert env.wd._dialog is dialog and dialog.isVisible()
    assert dialog.status.text().startswith('連線已恢復') and dialog.seconds.text() == '12 秒'
    assert env.sounds == ['start']
    # Esc and window close do not dismiss it
    dialog.reject()
    dialog.close()
    env.app.processEvents()
    assert env.wd._dialog is dialog and dialog.isVisible()
    # only the confirm button does
    dialog.button.click()
    env.app.processEvents()
    assert env.wd._dialog is None
    assert env.sounds == ['start', 'stop']

def test_alarm_if_machine_never_answers_after_on(env:Any) -> None:
    env.aw.santoker = None
    env.aw.qmc.flagon = True
    env.tick(0)
    env.tick(TIMEOUT)
    assert env.wd._dialog is not None

def test_confirm_while_still_down_then_rearm(env:Any) -> None:
    env.aw.qmc.flagon = True
    env.tick(0)
    env.tick(1, data=True)
    env.tick(TIMEOUT)
    env.wd._dialog.confirm()
    env.app.processEvents()
    env.tick(30)
    assert env.wd._dialog is None # confirmed: no second alarm for the same outage
    env.tick(1, data=True) # data is back: armed again
    env.tick(TIMEOUT)
    assert env.wd._dialog is not None
    assert env.sounds == ['start', 'stop', 'start']

def test_simulator_never_alarms_but_test_shortcut_does(env:Any) -> None:
    env.aw.simulator = object()
    env.aw.qmc.flagon = True
    env.tick(0)
    env.tick(60)
    assert env.wd._dialog is None
    env.wd.toggle_test_stall()
    env.tick(TIMEOUT)
    assert env.wd._dialog is not None
    env.wd.toggle_test_stall() # simulated recovery
    env.tick(1)
    assert env.wd._dialog is not None and env.wd._dialog.status.text().startswith('連線已恢復')

def test_generic_device_error_readings(env:Any) -> None:
    env.aw.qmc.device = 0
    env.aw.qmc.flagon = True
    env.aw.qmc.on_temp1 = [200.0]
    env.aw.qmc.on_temp2 = [180.0]
    env.tick(0)
    env.tick(10)
    assert env.wd._dialog is None
    env.aw.qmc.on_temp1.append(-1)
    env.aw.qmc.on_temp2.append(-1)
    env.tick(TIMEOUT)
    assert env.wd._dialog is not None

def test_santoker_records_time_of_temperature_frames(monkeypatch:pytest.MonkeyPatch) -> None:
    import artisanlib.santoker as santoker_module
    monkeypatch.setattr(santoker_module.time, 'monotonic', lambda : 42.0)
    santoker = Santoker()
    assert santoker.getLastTempTime() == 0.0
    santoker.register_reading(Santoker.POWER, (60).to_bytes(3, 'big'))
    assert santoker.getLastTempTime() == 0.0 # not a temperature
    santoker.register_reading(Santoker.BT, (1978).to_bytes(3, 'big'))
    assert santoker.getLastTempTime() == 42.0 and santoker.getBT() == 197.8
