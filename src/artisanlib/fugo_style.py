#
# ABOUT
# FUGO CAFFE modification of Artisan (Coffed 5kg):
#   the look of the FUGO panels (paper white x navy), as designed in fugo_brand/fugo_theme.qss.
#
# The style sheet is applied to the FUGO panels only, never to the whole application: its general rules
# (*, QPushButton) would otherwise change Artisan's own windows.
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
import sys
from typing import Any, Final

from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtWidgets import QFrame, QWidget

_log: Final[logging.Logger] = logging.getLogger(__name__)

GREEN: Final[str] = '#2E8E6C'       # the set point / roast in force
GREEN_EDGE: Final[str] = '#1F6E51'
ROW_DONE: Final[str] = '#EDEFEE'
ROW_DONE_TEXT: Final[str] = '#5C6780'
ROW_CHANGED: Final[str] = '#DDE0F0'
ROW_EDIT: Final[str] = '#BFC5E4'
WELL: Final[str] = ('background: #FBFDFE; border: 1px solid #BFC6CC; border-top: 2px solid #98A1AE; border-radius: 5px;'
    ' font-family: "IBM Plex Mono", "Consolas"; font-weight: 600; color: #20275E;')


# the hint shown when the pointer rests on something: the general text colour of the sheet (navy) must not reach it
TOOLTIP: Final[str] = ('QToolTip { color: #20275E; background: #FFFFFF; border: 1px solid #20275E; padding: 6px 8px;'
    ' font-family: "Noto Sans TC", "Microsoft JhengHei"; font-size: 15px; font-weight: 500; }')


def brand_dir() -> str:
    """The fugo_brand folder (next to artisan.py, or inside the packaged app)."""
    here = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    candidates = [os.path.join(here, 'fugo_brand'), os.path.join(os.path.dirname(sys.executable), 'fugo_brand'),
        os.path.join(getattr(sys, '_MEIPASS', here), 'fugo_brand')]
    for c in candidates:
        if os.path.isfile(os.path.join(c, 'fugo_theme.qss')):
            return c
    return candidates[0]

_theme:str|None = None

def theme() -> str:
    """The designed style sheet, its pictures addressed where they are installed. Empty if the file is missing
    (the panels then keep Qt's plain look and stay usable)."""
    global _theme # pylint: disable=global-statement
    if _theme is None:
        try:
            folder = brand_dir()
            with open(os.path.join(folder, 'fugo_theme.qss'), encoding='utf-8') as f:
                text = f.read()
            # the rules for the menu bar and the main window are not for a panel
            lines = [line for line in text.splitlines() if not line.startswith(('QMenuBar', 'QMainWindow'))]
            _theme = '\n'.join(lines).replace('url(images/', 'url(' + folder.replace('\\', '/') + '/') + TOOLTIP
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
            _theme = ''
    return _theme

# what the panels need on top of the designed sheet: number fields that are spin boxes, sizes, quiet labels
PANEL_EXTRA: Final[str] = (
    'QLabel { background: transparent; }'
    'QLabel[state="idle"] { font-family: "Noto Sans TC", "Microsoft JhengHei"; font-size: 18px; font-weight: 700; color: #5C6780; }'
    'QPushButton { min-height: 34px; font-size: 15px; }'
    'QPushButton#step { min-width: 50px; max-width: 50px; min-height: 36px; font-size: 22px; }'
    'QSpinBox, QDoubleSpinBox { ' + WELL + ' font-size: 22px; min-height: 36px; min-width: 76px; }'
    'QSpinBox:focus, QDoubleSpinBox:focus { border-color: #4FC3E9; }'
    'QScrollArea { border: 0; background: transparent; }'
    'QCheckBox { font-size: 14px; }')

def panel_sheet() -> str:
    return theme() + PANEL_EXTRA


def set_props(widget:QWidget, **props:Any) -> bool:
    """Sets dynamic properties the style sheet selects on; re-polishes the widget when one changed."""
    changed = False
    for name, value in props.items():
        if widget.property(name) != value:
            widget.setProperty(name, value)
            changed = True
    if changed:
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)
        widget.update()
    return changed


class _Follow(QObject):
    def __init__(self, host:QWidget, frame:QFrame) -> None:
        super().__init__(host)
        self.host = host
        self.frame = frame

    def eventFilter(self, obj:Any, event:Any) -> bool:
        if obj is self.host and event is not None and event.type() in {QEvent.Type.Resize, QEvent.Type.Show}:
            self.frame.setGeometry(self.host.rect())
            self.frame.raise_()
        return False

def corner_frame(host:QWidget, name:str = 'panel') -> QFrame:
    """The four-corner frame of the design, laid over a panel. It does not take the mouse."""
    frame = QFrame(host)
    frame.setObjectName(name)
    frame.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    frame.setGeometry(host.rect())
    follow = _Follow(host, frame)
    host.installEventFilter(follow)
    frame.raise_()
    return frame


# ---- the designed keys, for sheets that select by object name (file manager, dialogs)

_KEYS: Final[dict[str, tuple[str, str, str, str, str, str]]] = {
    # kind: text, top, middle, bottom of the gradient, border colours (top right bottom left), pressed border
    'plain': ('#20275E', '#FFFFFF', '#F4F5F3', '#DDE1E1', '#FFFFFF #B3BAC2 #98A1AE #B3BAC2', '#98A1AE'),
    'primary': ('#FFFFFF', '#6373B8', '#4857A0', '#394789', '#A3B1E4 #313E7C #1F2960 #313E7C', '#1F2960'),
    'cyan': ('#0B1A45', '#A2E4F8', '#68C9EA', '#47B2D8', '#D6F5FE #3A9CC0 #1B7396 #3A9CC0', '#1B7396'),
    'danger': ('#A3192A', '#FFF8F8', '#FBE6E8', '#F3D2D6', '#FFFFFF #DDA9B0 #C58089 #DDA9B0', '#C58089'),
}

def key_rules(selector:str, kind:str = 'plain', edge:int = 4, checked:str|None = None) -> str:
    """Style sheet rules that give `selector` the raised key of the design: thick lower edge, sinks when pressed.
    `checked` names the kind a checked (toggled on) key takes."""
    text, top, mid, bottom, borders, pressed = _KEYS[kind]
    rules = (f'{selector} {{ color: {text}; background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {top},stop:0.5 {mid},stop:1 {bottom});'
        f' border-style: solid; border-color: {borders}; border-width: 1px 1px {edge}px 1px; border-radius: 7px; font-weight: 600; }}'
        f'{selector}:pressed {{ margin-top: {edge - 1}px; border-width: 1px; border-color: {pressed};'
        f' background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {bottom},stop:1 {mid}); }}'
        f'{selector}:disabled {{ color: #5C6780; background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #E8EDF2,stop:0.5 #E1E7ED,stop:1 #D9E0E8);'
        ' border-color: #F2F5F8 #C5CEDA #B6C0CE #C5CEDA; }')
    if checked is not None:
        ctext, _ctop, cmid, cbottom, _cb, cpressed = _KEYS[checked]
        rules += (f'{selector}:checked {{ color: {ctext}; margin-top: {edge - 1}px; border-width: 1px; border-color: {cpressed};'
            f' background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {cbottom},stop:1 {cmid}); }}')
    return rules
