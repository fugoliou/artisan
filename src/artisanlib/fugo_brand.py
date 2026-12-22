#
# ABOUT
# FUGO CAFFE modification of Artisan (Coffed 5kg): FUGO CAFFE branding
#   splash screen, thin navy bar on top of the main window, "about" window, colours for Artisan's own dialogs
#   and the FUGO menu (file manager, colours on/off, about)
#
# The logo is always the image of the fugo_brand folder, never typeset text. No logo on the chart or the alarm.
# Artisan's own "About" window with its authors and licence stays untouched.
#
# Integration points in the original Artisan code (keep on upstream merges), all in artisanlib/main.py main():
#   show_splash(app)            before the ApplicationWindow is created
#   install_brand(appWindow)    right after the ApplicationWindow is created
#   close_splash(appWindow)     after appWindow.show()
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
import time
from typing import Any, Final, TYPE_CHECKING

from PyQt6.QtCore import QRectF, QTimer, Qt
from PyQt6.QtGui import QAction, QColor, QFont, QKeySequence, QPainter, QPixmap, QShortcut
from PyQt6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QMenu, QPushButton, QSizePolicy, QSplashScreen, QToolBar,
    QVBoxLayout, QWidget)

from artisanlib import __version__
from artisanlib.util import getDataDirectory
from artisanlib.fugo_fileindex import INDEX_FILENAME, FileIndex
from artisanlib.fugo_files import brand_file, install_start_page, logo_label, open_file_manager

if TYPE_CHECKING:
    from artisanlib.main import ApplicationWindow # pylint: disable=unused-import

_log: Final[logging.Logger] = logging.getLogger(__name__)

NAVY: Final[str] = '#20275E'
NAVY_HOVER: Final[str] = '#2C3576'
NAVY_PRESSED: Final[str] = '#1A2050'
NAVY_900: Final[str] = '#14183C'
CYAN: Final[str] = '#4FC3E9'
CYAN_100: Final[str] = '#DFF3FB'
PAPER: Final[str] = '#F0F3F3'
SUNKEN: Final[str] = '#EBEFF1'
INK: Final[str] = '#33384A'
INK_MUTED: Final[str] = '#6E748C'
SUCCESS: Final[str] = '#2E7D62'
DANGER: Final[str] = '#A63A3A'
HAN_FONT: Final[str] = '"Noto Sans TC", "Microsoft JhengHei", sans-serif'
TAGLINE: Final[str] = '風味淺一點　講究多一點'
SOURCE_URL: Final[str] = 'https://github.com/artisan-roaster-scope/artisan'
SANTOKER_DEVICE_ID: Final[int] = 134
FILE_MANAGER_SHORTCUT: Final[str] = 'Ctrl+Shift+F'

# Colours for Artisan's own dialogs and menus. Kept to widgets inside dialogs and to the menus, so the main
# window (chart, LCDs, roast buttons), which Artisan styles itself, is not touched.
THEME: Final[str] = (
    f'QMenuBar {{ background: #FFFFFF; color: {INK}; }}'
    f'QMenuBar::item {{ background: transparent; padding: 4px 10px; }}'
    f'QMenuBar::item:selected {{ background: {CYAN_100}; color: {NAVY}; }}'
    f'QMenu {{ background: #FFFFFF; color: {INK}; border: 1px solid rgba(32,39,94,0.14); padding: 4px; }}'
    f'QMenu::item {{ padding: 6px 28px 6px 24px; border-radius: 4px; }}'
    f'QMenu::item:selected {{ background: {NAVY}; color: #FFFFFF; }}'
    f'QMenu::item:disabled {{ color: {INK_MUTED}; }}'
    'QMenu::separator { height: 1px; background: rgba(32,39,94,0.14); margin: 4px 8px; }'
    f'QToolTip {{ background: {NAVY_900}; color: #FFFFFF; border: none; padding: 4px 8px; }}'
    f'QDialog {{ background: {PAPER}; }}'
    f'QDialog QPushButton {{ background: #FFFFFF; color: {NAVY}; border: 1px solid rgba(32,39,94,0.28); border-radius: 8px;'
    ' padding: 5px 14px; min-height: 18px; }'
    f'QDialog QPushButton:hover {{ border-color: {NAVY}; background: #ECEEF6; }}'
    f'QDialog QPushButton:pressed {{ background: {CYAN_100}; }}'
    f'QDialog QPushButton:default {{ background: {NAVY}; color: #FFFFFF; border-color: {NAVY}; }}'
    f'QDialog QPushButton:default:hover {{ background: {NAVY_HOVER}; }}'
    f'QDialog QPushButton:default:pressed {{ background: {NAVY_PRESSED}; }}'
    f'QDialog QPushButton:disabled {{ background: #DCE2E5; color: {INK_MUTED}; border-color: transparent; }}'
    f'QDialog QGroupBox {{ border: 1px solid rgba(32,39,94,0.14); border-radius: 8px; margin-top: 10px; padding-top: 8px; }}'
    f'QDialog QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {NAVY}; }}'
    f'QDialog QTabWidget::pane {{ border: 1px solid rgba(32,39,94,0.14); border-radius: 8px; background: #FFFFFF; }}'
    f'QDialog QTabBar::tab {{ background: transparent; color: {INK_MUTED}; padding: 6px 14px; border: none;'
    ' border-bottom: 2px solid transparent; }'
    f'QDialog QTabBar::tab:selected {{ color: {NAVY}; border-bottom: 2px solid {CYAN}; }}'
    f'QDialog QLineEdit, QDialog QSpinBox, QDialog QDoubleSpinBox {{ background: #FFFFFF; border: 1px solid rgba(32,39,94,0.28);'
    ' border-radius: 6px; padding: 3px 6px; }'
    f'QDialog QLineEdit:focus, QDialog QSpinBox:focus, QDialog QDoubleSpinBox:focus {{ border-color: {CYAN}; }}'
    f'QDialog QTableView {{ alternate-background-color: {SUNKEN}; selection-background-color: {CYAN_100}; selection-color: {INK}; }}'
    f'QToolBar#fugoTopBar {{ background: {NAVY}; border: none; spacing: 10px; padding: 3px 12px; }}'
    f'QDockWidget {{ color: {NAVY}; }}')

# the bar keeps its colours also with the theme switched off
def bar_style() -> str:
    """The brand bar as designed (fugo_brand/fugo_theme.qss): navy gradient, raised white keys, the bean name on a plate."""
    from artisanlib.fugo_style import brand_dir, theme
    plate = brand_dir().replace('\\', '/') + '/plate.png'
    return (theme()
        + 'QToolBar#fugoTopBar { background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #36418A,stop:0.5 #2A336F,stop:1 #20275E);'
        ' border: 0; border-bottom: 2px solid #20275E; spacing: 12px; padding: 0 8px; }'
        'QToolBar#fugoTopBar QLabel { color: #FFFFFF; font-size: 16px; background: transparent; }'
        f'QToolBar#fugoTopBar QLabel#plate {{ border-image: url({plate}); color: #20275E; font-size: 26px; font-weight: 700; letter-spacing: 4px; }}'
        'QToolBar#fugoTopBar QPushButton { min-height: 36px; padding: 0 14px; font-size: 15px; }'
        'QToolBar#fugoTopBar QPushButton::menu-indicator { image: none; width: 0; }')


def _index() -> FileIndex:
    return FileIndex(os.path.join(getDataDirectory() or os.path.expanduser('~'), INDEX_FILENAME))


# ------------------------------------------------------------------ splash screen

_splash:QSplashScreen|None = None

def splash_pixmap(width:int = 640, height:int = 360) -> QPixmap:
    """Navy background, the white word mark centred, the tag line in light type below."""
    screen = QApplication.primaryScreen()
    ratio = screen.devicePixelRatio() if screen is not None else 1.0
    pix = QPixmap(round(width * ratio), round(height * ratio))
    pix.setDevicePixelRatio(ratio)
    pix.fill(QColor(NAVY))
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    logo = QPixmap(brand_file('logo-wordmark-white.png'))
    if not logo.isNull():
        w = width * 0.5
        h = w * logo.height() / logo.width()
        p.drawPixmap(QRectF((width - w) / 2, height * 0.42 - h / 2, w, h), logo, QRectF(logo.rect()))
    font = QFont()
    font.setFamilies(['Noto Sans TC', 'Microsoft JhengHei'])
    font.setPixelSize(17)
    font.setWeight(QFont.Weight.Light)
    font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 114) # 0.14em
    p.setFont(font)
    p.setPen(QColor('#FFFFFF'))
    p.drawText(QRectF(0, height * 0.66, width, 30), Qt.AlignmentFlag.AlignCenter, TAGLINE)
    small = QFont(font)
    small.setPixelSize(11)
    small.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 100)
    p.setFont(small)
    p.setPen(QColor(255, 255, 255, 150))
    p.drawText(QRectF(0, height - 30, width, 20), Qt.AlignmentFlag.AlignCenter, f'based on Artisan {__version__}')
    p.end()
    return pix

def show_splash(app:Any) -> None:
    global _splash # pylint: disable=global-statement
    try:
        _splash = QSplashScreen(splash_pixmap())
        _splash.show()
        app.processEvents()
    except Exception as e: # pylint: disable=broad-except
        _log.exception(e)

def close_splash(window:QWidget) -> None:
    global _splash # pylint: disable=global-statement
    try:
        if _splash is not None:
            _splash.finish(window)
            _splash = None
    except Exception as e: # pylint: disable=broad-except
        _log.exception(e)


# ------------------------------------------------------------------ about

class AboutDialog(QDialog):

    def __init__(self, aw:'ApplicationWindow') -> None:
        super().__init__(aw)
        self.setWindowTitle('關於 FUGO CAFFÈ 烘焙版')
        self.setStyleSheet(f'QDialog {{ background: #FFFFFF; }} QLabel {{ font-family: {HAN_FONT}; color: {INK}; font-size: 14px; }}')
        self.setFixedWidth(520)
        title = QLabel('FUGO CAFFÈ 烘焙版（Coffed 5kg）')
        title.setStyleSheet(f'font-size: 20px; font-weight: 600; color: {NAVY};')
        tagline = QLabel(TAGLINE)
        tagline.setStyleSheet(f'color: {INK_MUTED}; letter-spacing: 2px;')
        text = QLabel(
            f'本程式以開源軟體 <b>Artisan {__version__}</b> 為基礎修改。<br><br>'
            '<b>FUGO 新增的功能</b><br>'
            '・烘豆機斷線偵測與警報<br>'
            '・背景曲線回放的手動接手／接回<br>'
            '・烘豆中修改設定點<br>'
            '・檔案管理視窗<br><br>'
            '<b>Artisan 原作與授權</b><br>'
            'Artisan — Visual Scope for Coffee Roasters<br>'
            'Copyright © 2010–2026 The Artisan Team，Marko Luther（維護者）與所有貢獻者。<br>'
            '完整的作者與貢獻者名單請見「說明 → 關於 Artisan」。<br><br>'
            '授權：<b>GNU Affero General Public License v3（AGPL-3.0）</b>。<br>'
            '本修改版同樣以 AGPL-3.0 授權；提供給他人使用時必須一併提供修改後的原始碼。<br>'
            f'Artisan 原始碼：<a href="{SOURCE_URL}">{SOURCE_URL}</a><br><br>'
            '本程式不提供任何擔保。')
        text.setWordWrap(True)
        text.setOpenExternalLinks(True)
        text.setTextFormat(Qt.TextFormat.RichText)
        close = QPushButton('關閉')
        close.setStyleSheet(f'QPushButton {{ background: {NAVY}; color: #FFFFFF; border: none; border-radius: 8px; padding: 8px 24px;'
            f' font-family: {HAN_FONT}; font-size: 15px; }} QPushButton:hover {{ background: {NAVY_HOVER}; }}')
        close.clicked.connect(self.accept)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 32, 32, 24)
        layout.setSpacing(12)
        layout.addWidget(logo_label('logo-wordmark-navy.png', 44))
        layout.addSpacing(8)
        layout.addWidget(title)
        layout.addWidget(tagline)
        layout.addSpacing(4)
        layout.addWidget(text)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        layout.addLayout(row)


# ------------------------------------------------------------------ top bar

class TopBar(QToolBar):
    """Thin navy bar: logo on the left; connection state, bean name and batch on the right."""

    def __init__(self, aw:'ApplicationWindow') -> None:
        super().__init__('FUGO CAFFÈ', aw)
        self.aw = aw
        self.setObjectName('fugoTopBar')
        self.setMovable(False)
        self.setFloatable(False)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.setStyleSheet(bar_style())
        self.setFixedHeight(56)
        self.state = QLabel('')
        self.bean = QLabel('')   # the batch number, on the left
        lead = QWidget()
        lead.setFixedWidth(10)
        lead.setStyleSheet('background: transparent;')
        self.addWidget(lead)
        self.addWidget(logo_label('logo-wordmark-white.png', 20))
        self.addWidget(self.bean)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        spacer.setStyleSheet('background: transparent;')
        self.addWidget(spacer)
        # the bean name sits on a plate in the middle of the bar (not in the layout: it stays centred)
        self.plate = QLabel('', self)
        self.plate.setObjectName('plate')
        self.plate.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.plate.setFixedSize(520, 54)
        self.plate.setVisible(False)
        self.files = QPushButton('檔案管理')
        self.files.setToolTip(f'檔案管理（{FILE_MANAGER_SHORTCUT}）')
        self.files.clicked.connect(lambda _=False: open_file_manager(aw))
        self.more = QPushButton('FUGO')
        self.more.setToolTip('配色、關於')
        self.addWidget(self.state)
        gap = QWidget()
        gap.setFixedWidth(8)
        gap.setStyleSheet('background: transparent;')
        self.addWidget(gap)
        self.addWidget(self.files)
        self.addWidget(self.more)
        edge = QWidget()
        edge.setFixedWidth(6)
        edge.setStyleSheet('background: transparent;')
        self.addWidget(edge)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()

    def connection(self) -> tuple[str, str]:
        """(text, dot colour) of the connection state."""
        aw = self.aw
        qmc = aw.qmc
        if getattr(aw.app, 'artisanviewerMode', False):
            # a second Artisan: Artisan starts it as its viewer, which cannot connect or record (no ON/START)
            return '只能檢視：已有另一個 Artisan 在執行，請全部關掉再開', '#F0A24A'
        if not qmc.flagon:
            return '未連線', '#8F96C4'
        if aw.simulator is not None:
            return '模擬器', CYAN
        if qmc.device == SANTOKER_DEVICE_ID and aw.santoker is not None:
            last = aw.santoker.getLastTempTime()
            if last > 0 and time.monotonic() - last < 5:
                return '連線正常', '#6FD3A8'
            return '沒有收到資料', '#F0B4B4'
        if (len(qmc.temp2) > 0 and qmc.temp2[-1] != -1) or qmc.on_temp2 != -1:
            return '連線正常', '#6FD3A8'
        return '沒有收到資料', '#F0B4B4'

    def place_plate(self, name:str|None = None) -> None:
        """Centres the plate with the bean name; hidden while there is no name or no room between the two sides."""
        if name is not None and name != self.plate.text():
            self.plate.setText(name)
        x = (self.width() - self.plate.width()) // 2
        free = (self.bean.geometry().right() + 12 <= x) and (x + self.plate.width() <= self.state.geometry().left() - 12)
        self.plate.setVisible(bool(self.plate.text()) and free)
        self.plate.move(x, 0)
        self.plate.raise_()

    def resizeEvent(self, event:Any) -> None:
        super().resizeEvent(event)
        self.place_plate()

    def refresh(self) -> None:
        try:
            qmc = self.aw.qmc
            text, colour = self.connection()
            self.state.setText(f'<span style="color:{colour}">●</span> {text}')
            title = str(qmc.title)
            default_title = QApplication.translate('Scope Title', 'Roaster Scope')
            name = '' if title in {'', default_title} else title
            batch = ''
            if qmc.roastbatchnr:
                batch = f'批次 {qmc.roastbatchprefix}{qmc.roastbatchnr}'
            elif qmc.batchcounter > -1:
                batch = f'下一鍋批次 {qmc.batchprefix}{qmc.batchcounter + 1}'
            self.bean.setText(batch)
            self.place_plate(name)
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)


# ------------------------------------------------------------------ installation

_bar:TopBar|None = None
_keep:list[Any] = []

def apply_theme(on:bool) -> None:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        app.setStyleSheet(THEME if on else '')

def _toggle_theme(on:bool) -> None:
    index = _index()
    index.data['theme'] = bool(on)
    index.save()
    apply_theme(on)

def install_brand(aw:'ApplicationWindow') -> None:
    global _bar # pylint: disable=global-statement
    try:
        _bar = TopBar(aw)
        aw.addToolBar(Qt.ToolBarArea.TopToolBarArea, _bar)

        theme_on = bool(_index().data.get('theme', True))
        apply_theme(theme_on)

        # the shortcut and the FUGO menu live on the bar (Artisan rebuilds its own menu bar when the UI mode changes)
        shortcut = QShortcut(QKeySequence(FILE_MANAGER_SHORTCUT), aw)
        shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        shortcut.activated.connect(lambda: open_file_manager(aw))
        theme = QAction('FUGO 配色', aw)
        theme.setCheckable(True)
        theme.setChecked(theme_on)
        theme.toggled.connect(_toggle_theme)
        about = QAction('關於 FUGO CAFFÈ 烘焙版', aw)
        about.setMenuRole(QAction.MenuRole.NoRole)
        about.triggered.connect(lambda _=False: AboutDialog(aw).exec())
        menu = QMenu(_bar)
        menu.addAction(theme)
        menu.addAction(about)
        _bar.more.setMenu(menu)
        _keep.extend([menu, shortcut, theme, about])
        install_start_page(aw) # the bean picker instead of Artisan's start page
    except Exception as e: # pylint: disable=broad-except
        _log.exception(e)
