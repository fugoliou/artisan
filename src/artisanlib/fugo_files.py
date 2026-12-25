#
# ABOUT
# FUGO CAFFE modification of Artisan (Coffed 5kg):
#   requirement 4  file manager window
#
# One window to find, preview and apply roast records and background curves.
# Two ways to pick a file, switchable at any time:
#   大按鈕   origin -> kg -> files as large buttons (like a POS)
#   清單     origin and kg quick buttons above a sortable table
# All FUGO tags live in artisanlib/fugo_fileindex.py's index file; .alog files are never modified.
# Loading goes through Artisan's own aw.loadbackgroundRedraw() / aw.loadFile().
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

import datetime
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Final, TYPE_CHECKING

from PyQt6.QtCore import QDate, QFile, QMimeData, QPoint, QPointF, QRectF, QTimer, Qt
from PyQt6.QtGui import QColor, QDrag, QFont, QFontMetrics, QPainter, QPen, QPixmap, QPolygonF
from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDateEdit, QDialog, QFileDialog, QGridLayout,
    QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget, QMenu, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QStackedWidget,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QWidgetAction)

from artisanlib.util import deserialize, getDataDirectory
from artisanlib.fugo_beans import NO_REGION, build_name, group_key, parse_name, split_version, regions as catalogue_regions, suggest_fields
from artisanlib.fugo_fileindex import (plain_text, BACKGROUND, INDEX_FILENAME, NO_KG, RECORD, UNTAGGED, FileIndex, curve_points, extract_meta,
    format_seconds, kg_label, kg_sort_key, norm)

if TYPE_CHECKING:
    from artisanlib.main import ApplicationWindow # pylint: disable=unused-import

_log: Final[logging.Logger] = logging.getLogger(__name__)

NAVY: Final[str] = '#20275E'
NAVY_HOVER: Final[str] = '#2C3576'
CYAN: Final[str] = '#4FC3E9'
CYAN_700: Final[str] = '#1B87B4'
CYAN_100: Final[str] = '#DFF3FB'
PAPER: Final[str] = '#F0F3F3'
SUNKEN: Final[str] = '#EBEFF1'
INK: Final[str] = '#33384A'
INK_MUTED: Final[str] = '#6E748C'
GOLD: Final[str] = '#C0B898'
DANGER: Final[str] = '#A63A3A'
LINE: Final[str] = 'rgba(32,39,94,0.14)'
HAN_FONT: Final[str] = '"Noto Sans TC", "Microsoft JhengHei", sans-serif'
MONO_FONT: Final[str] = '"IBM Plex Mono", Consolas, monospace'
FAVOURITES: Final[str] = '★ 常用'

from artisanlib.fugo_style import TOOLTIP, key_rules  # pylint: disable=wrong-import-position

# the look of the design (fugo_brand/fugo_theme.qss): paper white, navy, raised keys, sunken fields
STYLE: Final[str] = (
    'QDialog, QWidget#fugoFilesRoot { background: #E8EBEA; }'
    f'QWidget {{ font-family: {HAN_FONT}; color: {NAVY}; font-size: 15px; }}'
    + key_rules('QPushButton') + 'QPushButton { padding: 6px 12px; }'   # no min-height here: in a sheet it would undo the fixed size of the tiles
    + key_rules('QPushButton#primary', 'primary', 6) + 'QPushButton#primary { font-size: 20px; padding: 8px; min-height: 40px; }'
    + key_rules('QPushButton#danger', 'danger')
    + key_rules('QPushButton#chip', 'plain', 4, 'cyan')
    + key_rules('QPushButton#seg', 'plain', 4, 'primary') + 'QPushButton#seg { padding: 5px 18px; }'
    + f'QPushButton#crumb {{ border: none; background: transparent; color: #14658A; font-size: 17px; font-weight: 600; padding: 4px 6px; margin: 0; }}'
    f'QPushButton#crumb:disabled {{ color: {NAVY}; font-weight: 700; background: transparent; border: none; }}'
    # large POS style keys
    + key_rules('QPushButton#tile', 'plain', 6, 'cyan') + 'QPushButton#tile { font-size: 20px; font-weight: 700; padding: 8px; text-align: center; }'
    'QLineEdit, QDateEdit, QComboBox { background: #FBFDFE; border: 1px solid #BFC6CC; border-top: 2px solid #98A1AE; border-radius: 5px;'
    ' padding: 5px 8px; min-height: 24px; }'
    f'QLineEdit:focus, QDateEdit:focus {{ border-color: {CYAN}; }}'
    'QTableWidget { background: #FFFFFF; alternate-background-color: #F6F7F6; border: 1px solid #BFC6CC; gridline-color: #DCE3EB;'
    f' selection-background-color: #BFC5E4; selection-color: {NAVY}; font-size: 16px; }}'
    'QHeaderView::section { background: #EDEFEE; color: #3C4766; font-size: 14px; font-weight: 700; border: 0;'
    ' border-bottom: 1px solid #98A1AE; padding: 0 8px; min-height: 32px; }'
    'QCheckBox::indicator { width: 20px; height: 20px; }'
    'QScrollArea { border: none; background: transparent; }'
    'QLabel { background: transparent; }'
    'QMenu { background: #FCFCFA; border: 1px solid #98A1AE; } QMenu::item { padding: 6px 18px; } QMenu::item:selected { background: #BFC5E4; }'
    'QWidget#card { background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #FCFCFA,stop:1 #F3F5F3); border: 1px solid #98A1AE; border-radius: 4px; }'
    'QWidget#header { background: transparent; }' + TOOLTIP)


CURVE_MIME: Final[str] = 'application/x-fugo-curve'   # a curve file dragged from the picker (its path, UTF-8)


class DragTile(QPushButton):
    """A tile of the picker. One standing for a file can be dragged, e.g. onto the schedule (fugo_schedule.py);
    a plain tap still selects it."""

    def __init__(self, text:str) -> None:
        super().__init__(text)
        self.drag_path:str = ''
        self._press:QPoint|None = None

    def mousePressEvent(self, event:Any) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event:Any) -> None:
        if (self.drag_path and self._press is not None and event.buttons() & Qt.MouseButton.LeftButton
                and (event.position().toPoint() - self._press).manhattanLength() >= QApplication.startDragDistance()):
            self._press = None
            self.setDown(False)   # this is a drag, not a tap
            drag = QDrag(self)
            drag.setMimeData(curve_mime(self.drag_path))
            picture = self.grab()
            if picture.width() > 240:
                picture = picture.scaledToWidth(240, Qt.TransformationMode.SmoothTransformation)
            drag.setPixmap(picture)
            drag.setHotSpot(QPoint(picture.width() // 2, picture.height() // 2))
            drag.exec(Qt.DropAction.CopyAction)
            return
        super().mouseMoveEvent(event)


def curve_mime(path:str) -> QMimeData:
    data = QMimeData()
    data.setData(CURVE_MIME, path.encode('utf-8'))
    return data

def dropped_curve(mime:Any) -> str:
    """Path of the curve file a drag carries; '' if it carries none."""
    try:
        if mime is not None and mime.hasFormat(CURVE_MIME):
            return bytes(mime.data(CURVE_MIME)).decode('utf-8')
    except Exception: # pylint: disable=broad-except
        pass
    return ''


RECORD_TEMPLATE: Final[str] = '~date_~time_~title_~batch'   # e.g. 26-12-22_1435_花神圓豆_#569
RECORD_FOLDER: Final[str] = 'FUGO烘焙紀錄'

def ensure_autosave(aw:'ApplicationWindow') -> None:
    """Every roast is saved by itself with the date, the time, the bean and the batch number in its name.
    Looked after at every start (Artisan reads its own settings late, which may bring an older naming back),
    until the naming is chosen in 設定 ▾ → 自動存檔命名: from then on that choice is left alone."""
    try:
        index = FileIndex(os.path.join(getDataDirectory() or os.path.expanduser('~'), INDEX_FILENAME))
        if index.data.get('autosave_chosen'):
            return
        qmc = aw.qmc
        folder = str(qmc.autosavepath or '')
        if not folder or not os.path.isdir(folder):
            folder = os.path.join(aw.getDefaultPath() or os.path.expanduser('~'), RECORD_FOLDER)
            os.makedirs(folder, exist_ok=True)
        if qmc.autosavepath == folder and qmc.autosaveflag and '~title' in str(qmc.autosaveprefix):
            return   # as wanted already
        qmc.autosavepath = folder
        if '~title' not in str(qmc.autosaveprefix):   # the bean is in the name of every record
            qmc.autosaveprefix = RECORD_TEMPLATE
        qmc.autosaveflag = 1
        index.add_folder(folder)
        index.data['autosave_set'] = True
        index.save()
        page = globals().get('_start_page')
        if page is not None:   # the picker already open keeps its own copy of the index
            page.index.add_folder(folder)
            page.index.data['autosave_set'] = True
    except Exception as e: # pylint: disable=broad-except
        _log.exception(e)


def brand_file(name:str) -> str:
    """Path of a file of the fugo_brand folder (next to artisan.py, or inside the packaged app)."""
    here = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    candidates = [os.path.join(here, 'fugo_brand', name)]
    try:
        import sys
        candidates.append(os.path.join(os.path.dirname(sys.executable), 'fugo_brand', name))
        candidates.append(os.path.join(getattr(sys, '_MEIPASS', here), 'fugo_brand', name))
    except Exception: # pylint: disable=broad-except
        pass
    for c in candidates:
        if os.path.isfile(c):
            return c
    return candidates[0]

def logo_label(name:str, height:int) -> QLabel:
    """The FUGO CAFFE word mark as an image (never typeset), scaled to the given height."""
    label = QLabel()
    pix = QPixmap(brand_file(name))
    if not pix.isNull():
        ratio = QApplication.primaryScreen().devicePixelRatio() if QApplication.primaryScreen() is not None else 1.0
        scaled = pix.scaledToHeight(round(height * ratio), Qt.TransformationMode.SmoothTransformation)
        scaled.setDevicePixelRatio(ratio)
        label.setPixmap(scaled)
        label.setMinimumWidth(88)
    label.setAccessibleName('FUGO CAFFÈ')
    return label


@dataclass
class Entry:
    path:str
    kind:str
    origin:str      # country
    region:str
    kg:float|None
    favourite:bool
    meta:dict[str, Any] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return os.path.splitext(os.path.basename(self.path))[0]

    @property
    def kg_group(self) -> str:
        return kg_label(self.kg)

    @property
    def epoch(self) -> float:
        epoch = float(self.meta.get('epoch') or 0)
        if epoch <= 0:
            try:
                epoch = os.path.getmtime(self.path)
            except OSError:
                epoch = 0
        return epoch

    @property
    def date_text(self) -> str:
        return datetime.datetime.fromtimestamp(self.epoch).strftime('%Y-%m-%d %H:%M') if self.epoch > 0 else ''

    def matches(self, words:list[str]) -> bool:
        hay = ' '.join([self.name, self.origin, self.region, str(self.meta.get('title', '')), str(self.meta.get('beans', '')),
            str(self.meta.get('batch', '')), str(self.meta.get('notes', ''))]).lower()
        return all(w in hay for w in words)


class CurvePreview(QWidget):
    """Small drawing of the BT and ET curves of a profile between CHARGE and DROP."""

    def __init__(self) -> None:
        super().__init__()
        self.points:dict[str, list[float]] = {'t': [], 'bt': [], 'et': []}
        self.setMinimumHeight(120)

    def set_points(self, points:dict[str, list[float]]) -> None:
        self.points = points
        self.update()

    def paintEvent(self, _event:Any) -> None: # pylint: disable=invalid-name
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor(32, 39, 94, 36), 1))
        p.setBrush(QColor('#FFFFFF'))
        p.drawRoundedRect(area, 8, 8)
        t = self.points.get('t', [])
        series = [(self.points.get('et', []), QColor(CYAN_700)), (self.points.get('bt', []), QColor(NAVY))]
        values = [v for s, _ in series for v in s if v is not None and v > 0]
        if len(t) < 2 or not values:
            p.setPen(QColor(INK_MUTED))
            p.drawText(area, Qt.AlignmentFlag.AlignCenter, '點一個檔案看曲線')
            p.end()
            return
        plot = area.adjusted(40, 12, -12, -24)
        lo, hi = min(values), max(values)
        lo, hi = lo - (hi - lo) * 0.05, hi + (hi - lo) * 0.05
        if hi <= lo:
            hi = lo + 1
        tmax = max(t[-1], 1.0)
        p.setPen(QPen(QColor(32, 39, 94, 26), 1))
        font = p.font()
        font.setPixelSize(11)
        p.setFont(font)
        for k in range(5):
            y = plot.bottom() - plot.height() * k / 4
            p.setPen(QPen(QColor(32, 39, 94, 26), 1))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            p.setPen(QColor(INK_MUTED))
            p.drawText(QRectF(area.left(), y - 8, 36, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f'{lo + (hi - lo) * k / 4:.0f}')
        minutes = int(tmax // 60)
        step = max(1, minutes // 6)
        for m in range(0, minutes + 1, step):
            x = plot.left() + plot.width() * (m * 60) / tmax
            p.drawText(QRectF(x - 16, plot.bottom() + 4, 32, 16), Qt.AlignmentFlag.AlignCenter, str(m))
        for data, colour in series:
            if len(data) != len(t):
                continue
            poly = QPolygonF([QPointF(plot.left() + plot.width() * ti / tmax, plot.bottom() - plot.height() * (v - lo) / (hi - lo))
                for ti, v in zip(t, data, strict=True) if v is not None and v > 0])
            p.setPen(QPen(colour, 2))
            p.drawPolyline(poly)
        p.end()


class OriginsDialog(QDialog):
    """Add, order and remove the origin quick buttons."""

    def __init__(self, parent:QWidget, index:FileIndex) -> None:
        super().__init__(parent)
        self.index = index
        self.setWindowTitle('國家順序')
        self.setStyleSheet(STYLE)
        self.resize(360, 460)
        self.list = QListWidget()
        self.list.setStyleSheet(f'QListWidget {{ background: #FFFFFF; border: 1px solid {LINE}; border-radius: 8px; font-size: 16px; }}'
            f'QListWidget::item {{ padding: 8px; }} QListWidget::item:selected {{ background: {CYAN_100}; color: {INK}; }}')
        add = QPushButton('新增')
        up = QPushButton('上移')
        down = QPushButton('下移')
        remove = QPushButton('移除')
        remove.setObjectName('danger')
        close = QPushButton('完成')
        close.setObjectName('primary')
        add.clicked.connect(self._add)
        up.clicked.connect(lambda _=False: self._move(-1))
        down.clicked.connect(lambda _=False: self._move(1))
        remove.clicked.connect(self._remove)
        close.clicked.connect(self.accept)
        side = QVBoxLayout()
        for b in (add, up, down, remove):
            side.addWidget(b)
        side.addStretch(1)
        body = QHBoxLayout()
        body.addWidget(self.list, 1)
        body.addLayout(side)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('國家按鈕的順序就是這裡的順序。'))
        layout.addLayout(body, 1)
        layout.addWidget(close)
        self._fill()

    def _fill(self, select:str|None = None) -> None:
        self.list.clear()
        self.list.addItems(self.index.origins())
        if select in self.index.origins():
            self.list.setCurrentRow(self.index.origins().index(select))

    def _current(self) -> str|None:
        item = self.list.currentItem()
        return item.text() if item is not None else None

    def _add(self) -> None:
        text, ok = QInputDialog.getText(self, '新增國家', '國家名稱')
        if ok and text.strip():
            self.index.add_origin(text.strip())
            self._fill(text.strip())

    def _move(self, delta:int) -> None:
        origin = self._current()
        if origin:
            self.index.move_origin(origin, delta)
            self._fill(origin)

    def _remove(self) -> None:
        origin = self._current()
        if origin and QMessageBox.question(self, '移除國家', f'移除「{origin}」？\n手動標成這個國家的檔案會變回未分類，檔案本身不會刪除。') \
                == QMessageBox.StandardButton.Yes:
            self.index.remove_origin(origin)
            self._fill()


class AutosaveDialog(QDialog):
    """Automatic naming of the roast records: sets Artisan's own autosave options."""

    PRESETS: Final[tuple[tuple[str, str], ...]] = (
        ('日期_時間_豆名_批次（建議）', '~date_~time_~title_~batch'),
        ('日期_豆名_批次', '~date_~title_~batch'),
        ('批次_日期_時間（Artisan 預設）', '~batch_~date_~time'),
        ('豆名_批次_日期', '~title_~batch_~date'))

    def __init__(self, parent:QWidget, aw:'ApplicationWindow') -> None:
        super().__init__(parent)
        self.aw = aw
        self.setWindowTitle('自動存檔命名')
        self.setStyleSheet(STYLE)
        self.resize(560, 300)
        qmc = aw.qmc
        self.enabled = QCheckBox('烘完自動存檔（下豆後關閉記錄時）')
        self.enabled.setChecked(bool(qmc.autosaveflag))
        self.preset = QComboBox()
        for label, template in self.PRESETS:
            self.preset.addItem(label, template)
        self.preset.addItem('自訂', '')
        self.template = QLineEdit(str(qmc.autosaveprefix))
        self.folder = QLineEdit(str(qmc.autosavepath))
        browse = QPushButton('選資料夾')
        browse.clicked.connect(self._browse)
        self.preview = QLabel('')
        self.preview.setStyleSheet(f'font-family: {MONO_FONT}; color: {NAVY};')
        templates = [t for _, t in self.PRESETS]
        self.preset.setCurrentIndex(templates.index(str(qmc.autosaveprefix)) if str(qmc.autosaveprefix) in templates else len(templates))
        self.preset.currentIndexChanged.connect(self._preset_changed)
        self.template.textChanged.connect(self._update_preview)
        save = QPushButton('儲存')
        save.setObjectName('primary')
        save.clicked.connect(self._save)
        cancel = QPushButton('取消')
        cancel.clicked.connect(self.reject)
        grid = QGridLayout()
        grid.addWidget(self.enabled, 0, 0, 1, 3)
        grid.addWidget(QLabel('命名規則'), 1, 0)
        grid.addWidget(self.preset, 1, 1, 1, 2)
        grid.addWidget(QLabel('樣板'), 2, 0)
        grid.addWidget(self.template, 2, 1, 1, 2)
        grid.addWidget(QLabel('存到'), 3, 0)
        grid.addWidget(self.folder, 3, 1)
        grid.addWidget(browse, 3, 2)
        grid.addWidget(QLabel('檔名範例'), 4, 0)
        grid.addWidget(self.preview, 4, 1, 1, 2)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout = QVBoxLayout(self)
        layout.addLayout(grid)
        note = QLabel('豆名是開始記錄時那條背景曲線的豆名。檔名要以「日期_時間」開頭，才會被歸到「烘焙紀錄」並按天排列。'
            '批次號用的是 Artisan 的批次計數（設定 → 批次）。')
        note.setWordWrap(True)
        note.setStyleSheet(f'font-size: 12px; color: {INK_MUTED};')
        layout.addWidget(note)
        layout.addStretch(1)
        layout.addLayout(buttons)
        self._update_preview()

    def _preset_changed(self) -> None:
        template = self.preset.currentData()
        if template:
            self.template.setText(template)

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, '自動存檔的資料夾', self.folder.text())
        if folder:
            self.folder.setText(folder)

    def _update_preview(self) -> None:
        try:
            self.preview.setText(self.aw.generateFilename(self.template.text(), previewmode=2))
        except Exception as e: # pylint: disable=broad-except
            _log.debug(e)
            self.preview.setText('')

    def _save(self) -> None:
        if self.enabled.isChecked() and not os.path.isdir(self.folder.text()):
            QMessageBox.warning(self, '自動存檔命名', '請先選一個存在的資料夾。')
            return
        qmc = self.aw.qmc
        qmc.autosaveprefix = self.template.text()
        qmc.autosavepath = self.folder.text()
        qmc.autosaveflag = 1 if self.enabled.isChecked() else 0
        try:   # chosen by hand: not set back at the next start
            index = FileIndex(os.path.join(getDataDirectory() or os.path.expanduser('~'), INDEX_FILENAME))
            index.data['autosave_chosen'] = True
            index.save()
            page = globals().get('_start_page')
            if page is not None:
                page.index.data['autosave_chosen'] = True
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
        self.accept()


class RenameDialog(QDialog):
    """Proposes file names of the scheme 國家_豆名_公斤kg[_版本] for the background curves.
    Every field can be corrected; nothing is renamed before 套用 is pressed, and the last run can be undone."""

    COLUMNS: Final[tuple[str, ...]] = ('改', '目前檔名', '國家', '產區', '豆名', '公斤', '版本', '新檔名')

    def __init__(self, parent:QWidget, index:FileIndex, entries:list['Entry']) -> None:
        super().__init__(parent)
        self.index = index
        self.entries = entries
        self.renamed:list[tuple[str, str]] = []
        self._filling = False
        self.setWindowTitle('整理檔名')
        self.setStyleSheet(STYLE)
        self.resize(1240, 720)
        intro = QLabel('檔名規則：<b>國家_豆名_公斤kg</b>，改過設定點的版本後面再加批次（例如 _#556）。'
            '下面是依豆單建議的結果，每一格都可以直接改；國家、豆名、公斤三格都有填才會改名。')
        intro.setWordWrap(True)
        intro.setTextFormat(Qt.TextFormat.RichText)
        self.all_files = QCheckBox('也列出已經符合規則的檔案')
        self.all_files.toggled.connect(lambda _on=False: self._fill())
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(list(self.COLUMNS))
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        vh = self.table.verticalHeader()
        if vh is not None:
            vh.setVisible(False)
            vh.setDefaultSectionSize(36)
        hh = self.table.horizontalHeader()
        if hh is not None:
            hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
            hh.setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnHidden(3, True) # region: not used, FUGO sorts by country only
        self.table.itemChanged.connect(self._item_changed)
        self.summary = QLabel('')
        self.summary.setStyleSheet(f'color: #3C4766; font-size: 13px;')
        self.undo = QPushButton('還原上一次改名')
        self.undo.clicked.connect(self._undo)
        apply = QPushButton('套用改名')
        apply.setObjectName('primary')
        apply.clicked.connect(self._apply)
        close = QPushButton('關閉')
        close.clicked.connect(self.accept)
        foot = QHBoxLayout()
        foot.addWidget(self.summary, 1)
        foot.addWidget(self.undo)
        foot.addWidget(close)
        foot.addWidget(apply)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)
        layout.addWidget(intro)
        layout.addWidget(self.all_files)
        layout.addWidget(self.table, 1)
        layout.addLayout(foot)
        self._fill()

    def _fill(self) -> None:
        self._filling = True
        rows:list[tuple[Entry, dict[str, object]]] = []
        for e in sorted(self.entries, key=lambda x: group_key(x.name)):
            fields = suggest_fields(e.name, e.kg, str(e.meta.get('title', '')), str(e.meta.get('beans', '')))
            tags = self.index.tags(e.path)
            if tags.get('origin'):
                fields['country'] = tags['origin']
            proposed = build_name(str(fields['country']), str(fields['bean']),
                fields['kg'] if isinstance(fields['kg'], (int, float)) else None, str(fields['version']))
            if proposed != e.name or self.all_files.isChecked():
                rows.append((e, fields))
        self.table.setRowCount(len(rows))
        for r, (e, fields) in enumerate(rows):
            check = QTableWidgetItem('')
            check.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            check.setCheckState(Qt.CheckState.Checked)
            check.setData(Qt.ItemDataRole.UserRole, e.path)
            self.table.setItem(r, 0, check)
            old = QTableWidgetItem(e.name)
            old.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.table.setItem(r, 1, old)
            kg = fields['kg']
            for c, text in ((2, str(fields['country'])), (3, str(fields['region'])), (4, str(fields['bean'])),
                    (5, f'{kg:g}' if isinstance(kg, (int, float)) else ''), (6, str(fields['version']))):
                self.table.setItem(r, c, QTableWidgetItem(text))
            new = QTableWidgetItem('')
            new.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.table.setItem(r, 7, new)
        self._filling = False
        for r in range(self.table.rowCount()):
            self._update_row(r)
        self._update_summary()

    def _text(self, row:int, col:int) -> str:
        item = self.table.item(row, col)
        return item.text().strip() if item is not None else ''

    def new_name(self, row:int) -> str:
        try:
            kg:float|None = float(self._text(row, 5).lower().replace('kg', ''))
        except ValueError:
            kg = None
        return build_name(self._text(row, 2), self._text(row, 4), kg, self._text(row, 6))

    def _update_row(self, row:int) -> None:
        self._filling = True
        name = self.new_name(row)
        target = self.table.item(row, 7)
        check = self.table.item(row, 0)
        if target is not None and check is not None:
            same = name == self._text(row, 1)
            target.setText(name if name else '（國家、豆名、公斤要填）')
            target.setForeground(QColor(INK_MUTED if (not name or same) else NAVY))
            for c in (2, 4, 5):
                item = self.table.item(row, c)
                if item is not None:
                    item.setBackground(QColor('#FBE9E9' if not item.text().strip() else '#FFFFFF' if row % 2 == 0 else SUNKEN))
        self._filling = False

    def _item_changed(self, item:QTableWidgetItem) -> None:
        if not self._filling:
            if item.column() in (2, 3, 4, 5, 6):
                self._update_row(item.row())
            self._update_summary()

    def pairs(self) -> list[tuple[str, str]]:
        """(path, new name) of the rows ticked, complete and really changing the name."""
        result:list[tuple[str, str]] = []
        for r in range(self.table.rowCount()):
            check = self.table.item(r, 0)
            name = self.new_name(r)
            if check is not None and check.checkState() == Qt.CheckState.Checked and name and name != self._text(r, 1):
                result.append((str(check.data(Qt.ItemDataRole.UserRole)), name))
        return result

    def _update_summary(self) -> None:
        self.summary.setText(f'列出 {self.table.rowCount()} 個檔案，其中 {len(self.pairs())} 個會改名。紅底的格子還沒填。')
        self.undo.setEnabled(bool(self.index.last_rename()))

    def _apply(self) -> None:
        pairs = self.pairs()
        if not pairs:
            QMessageBox.information(self, '整理檔名', '沒有要改名的檔案。')
            return
        if QMessageBox.question(self, '整理檔名', f'要把 {len(pairs)} 個檔案改成新的檔名嗎？\n改完可以按「還原上一次改名」改回來。') \
                != QMessageBox.StandardButton.Yes:
            return
        # country and region are kept as tags too, so they survive whatever the file is called later
        fields = {str(self.table.item(r, 0).data(Qt.ItemDataRole.UserRole)): (self._text(r, 2), self._text(r, 3)) # type: ignore[union-attr]
            for r in range(self.table.rowCount())}
        done, errors = self.index.rename_batch(pairs)
        for old, new in done:
            country, region = fields.get(old, ('', ''))
            self.index.set_origin(new, country or None)
            for e in self.entries:
                if e.path == old:
                    e.path = new
        self.index.save()
        self.renamed.extend(done)
        if errors:
            QMessageBox.warning(self, '整理檔名', '這些檔案沒有改名：\n' + '\n'.join(errors))
        self._fill()

    def _undo(self) -> None:
        batch = self.index.last_rename()
        if not batch or QMessageBox.question(self, '還原上一次改名', f'把上一次改名的 {len(batch)} 個檔案改回原本的檔名？') \
                != QMessageBox.StandardButton.Yes:
            return
        done, errors = self.index.undo_last_rename()
        for new, old in done:
            for e in self.entries:
                if e.path == new:
                    e.path = old
        self.index.save()
        self.renamed.extend(done)
        if errors:
            QMessageBox.warning(self, '還原上一次改名', '這些檔案沒有還原：\n' + '\n'.join(errors))
        self._fill()


queue_hook:Any = None   # set by artisanlib/fugo_schedule.py: called with the path of a curve to be scheduled


class FileManagerDialog(QDialog):

    RECORD_COLUMNS: Final[tuple[str, ...]] = ('日期', '豆名', '批次', '入豆重量', '烘焙時間', '產區', '備註')
    BACKGROUND_COLUMNS: Final[tuple[str, ...]] = ('名稱', '國家', '公斤數', '烘焙時間', '日期', '常用')

    def __init__(self, aw:'ApplicationWindow', embedded:bool = False) -> None:
        super().__init__(aw)
        self._laid_out:tuple[int, int] = (0, 0)
        self.embedded = embedded   # shown as Artisan's start page instead of a window of its own
        self.aw = aw
        data_dir = getDataDirectory() or os.path.expanduser('~')
        self.index = FileIndex(os.path.join(data_dir, INDEX_FILENAME))
        self.entries:list[Entry] = []
        self.kind:str = BACKGROUND
        self.mode:str = 'list' if self.index.data.get('mode') == 'list' else 'pos'
        self.pos_origin:str|None = None      # POS drill down: country, region, kg
        self.pos_region:str|None = None
        self.pos_kg:str|None = None
        self.pos_bean:str|None = None   # a bean with several batches/versions is opened: its files are compared
        self.list_origins:set[str] = set()   # list quick buttons
        self.list_regions:set[str] = set()
        self.list_kgs:set[str] = set()
        self.sort_column:int|None = None     # None: the order set by hand
        self.sort_descending:bool = False
        self.selected:list[str] = []
        self._shown:list[Entry] = []
        self._tiles:dict[str, QPushButton] = {}

        self.setWindowTitle('檔案管理')
        self.setStyleSheet(STYLE)
        self.resize(1320, 820)
        self._build()
        self._default_folders()
        self.rescan()

    # ---------------------------------------------------------------- construction

    def _seg(self, text:str, checked:bool, first:bool, last:bool) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName('seg')
        b.setCheckable(True)
        b.setChecked(checked)
        radius = ('border-top-left-radius: 8px; border-bottom-left-radius: 8px;' if first else '') + \
            ('border-top-right-radius: 8px; border-bottom-right-radius: 8px;' if last else '')
        b.setStyleSheet(f'QPushButton#seg {{ {radius} }}')
        return b

    def _build(self) -> None:
        # header: logo, tabs, mode switch
        header = QWidget()
        header.setObjectName('header')
        hl = QHBoxLayout(header)
        hl.setContentsMargins(16, 8, 16, 8)
        hl.setSpacing(12)
        if not self.embedded:   # on the start page the bar above already shows the logo
            hl.addWidget(logo_label('logo-wordmark-navy.png', 22))
        title = QLabel('檔案管理')
        title.setStyleSheet(f'font-size: 18px; font-weight: 700; letter-spacing: 2px; color: {NAVY};')
        hl.addWidget(title)
        hl.addSpacing(8)
        self.tab_bg = self._seg('背景曲線', True, True, False)
        self.tab_rec = self._seg('烘焙紀錄', False, False, True)
        self.tab_bg.clicked.connect(lambda _=False: self.set_kind(BACKGROUND))
        self.tab_rec.clicked.connect(lambda _=False: self.set_kind(RECORD))
        tabs = QHBoxLayout()
        tabs.setSpacing(0)
        tabs.addWidget(self.tab_bg)
        tabs.addWidget(self.tab_rec)
        hl.addLayout(tabs)
        hl.addStretch(1)
        hl.addWidget(QLabel('選取方式'))
        self.mode_pos = self._seg('大按鈕', self.mode == 'pos', True, False)
        self.mode_list = self._seg('清單', self.mode == 'list', False, True)
        self.mode_pos.clicked.connect(lambda _=False: self.set_mode('pos'))
        self.mode_list.clicked.connect(lambda _=False: self.set_mode('list'))
        modes = QHBoxLayout()
        modes.setSpacing(0)
        modes.addWidget(self.mode_pos)
        modes.addWidget(self.mode_list)
        hl.addLayout(modes)

        # search row
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜尋檔名、豆名、批次、備註')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t='': self.refresh())
        self.date_on = QCheckBox('日期')
        self.date_from = QDateEdit(QDate.currentDate().addMonths(-1))
        self.date_to = QDateEdit(QDate.currentDate())
        for d in (self.date_from, self.date_to):
            d.setCalendarPopup(True)
            d.setDisplayFormat('yyyy-MM-dd')
            d.setEnabled(False)
            d.dateChanged.connect(lambda _d=None: self.refresh())
        self.date_on.toggled.connect(self._date_toggled)
        self.fav_only = QPushButton(FAVOURITES)
        self.fav_only.setObjectName('chip')
        self.fav_only.setCheckable(True)
        self.fav_only.toggled.connect(lambda _c=False: self.refresh())
        # things set up once in a while are behind one button, so the row fits a narrow window
        self.setup_menu = QMenu(self)
        for text, action in (('整理檔名（依豆單改成 國家_豆名_公斤kg）', self.tidy_names), ('國家順序', self.manage_origins),
                ('自動存檔命名', self.autosave_naming), ('資料夾', self.manage_folders),
                ('重算積分紀錄（所有烘焙紀錄）', self.rebuild_integrals)):
            entry = self.setup_menu.addAction(text)
            if entry is not None:
                entry.triggered.connect(lambda _=False, a=action: a())
        setup = QPushButton('設定 ▾')
        setup.setToolTip('整理檔名、國家順序、自動存檔命名、資料夾')
        setup.clicked.connect(lambda _=False: self.setup_menu.exec(setup.mapToGlobal(setup.rect().bottomLeft())))
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.search, 1)
        row.addWidget(self.date_on)
        row.addWidget(self.date_from)
        row.addWidget(QLabel('到'))
        row.addWidget(self.date_to)
        row.addWidget(self.fav_only)
        row.addWidget(setup)

        # POS page: bread crumbs and a grid of large buttons
        self.crumbs = QHBoxLayout()
        self.crumbs.setSpacing(2)
        self.tile_host = QWidget()
        self.tile_grid = QGridLayout(self.tile_host)
        self.tile_grid.setSpacing(12)
        self.tile_grid.setContentsMargins(0, 0, 8, 0)
        self.tile_grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(self.tile_host)
        self.tile_host.setObjectName('fugoTiles')
        self.tile_host.setStyleSheet('QWidget#fugoTiles { background: transparent; }')
        self.pos_earlier = QPushButton('◀ 往前排')
        self.pos_later = QPushButton('往後排 ▶')
        self.pos_earlier.clicked.connect(lambda _=False: self.move_selected(-1))
        self.pos_later.clicked.connect(lambda _=False: self.move_selected(1))
        self.pos_hint = QLabel('')
        self.pos_hint.setStyleSheet(f'color: #3C4766; font-size: 13px;')
        pos_foot = QHBoxLayout()
        pos_foot.addWidget(self.pos_hint, 1)
        self.pos_delete = QPushButton('刪除')
        self.pos_delete.setObjectName('danger')
        self.pos_delete.setToolTip('把點選的檔案丟到資源回收筒（會先問一次）')
        self.pos_delete.clicked.connect(self.delete_selected)
        pos_foot.addWidget(self.pos_delete)
        pos_foot.addWidget(self.pos_earlier)
        pos_foot.addWidget(self.pos_later)
        pos_page = QWidget()
        pl = QVBoxLayout(pos_page)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.addLayout(self.crumbs)
        pl.addWidget(scroll, 1)
        pl.addLayout(pos_foot)

        # list page: quick buttons and a table
        self.origin_chips = QHBoxLayout()
        self.origin_chips.setSpacing(6)
        self.region_chips = QHBoxLayout()
        self.region_chips.setSpacing(6)
        self.kg_chips = QHBoxLayout()
        self.kg_chips.setSpacing(6)
        self.table = QTableWidget(0, 1)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        vh = self.table.verticalHeader()
        if vh is not None:
            vh.setVisible(False)
            vh.setDefaultSectionSize(36)
        hh = self.table.horizontalHeader()
        if hh is not None:
            hh.setSectionsClickable(True)
            hh.sectionClicked.connect(self._header_clicked)
            hh.setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._table_selection)
        self.table.cellDoubleClicked.connect(lambda _r=0, _c=0: self.apply_selected())
        self.list_up = QPushButton('上移')
        self.list_down = QPushButton('下移')
        self.list_manual = QPushButton('回到自訂順序')
        self.list_up.clicked.connect(lambda _=False: self.move_selected(-1))
        self.list_down.clicked.connect(lambda _=False: self.move_selected(1))
        self.list_manual.clicked.connect(self._manual_order)
        self.list_hint = QLabel('')
        self.list_hint.setStyleSheet(f'color: #3C4766; font-size: 13px;')
        list_foot = QHBoxLayout()
        list_foot.addWidget(self.list_hint, 1)
        list_foot.addWidget(self.list_manual)
        list_foot.addWidget(self.list_up)
        list_foot.addWidget(self.list_down)
        list_page = QWidget()
        ll = QVBoxLayout(list_page)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addLayout(self.origin_chips)
        ll.addLayout(self.kg_chips)
        ll.addWidget(self.table, 1)
        ll.addLayout(list_foot)

        # texts and the rows of quick buttons must not force the window wider than the screen has room for
        for label in (self.pos_hint, self.list_hint):
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        for page in (pos_page, list_page):
            page.setMinimumWidth(0)
            page.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.stack = QStackedWidget()
        self.stack.setMinimumWidth(330)
        self.stack.addWidget(pos_page)
        self.stack.addWidget(list_page)
        self.stack.setCurrentIndex(0 if self.mode == 'pos' else 1)

        # preview card
        card = QWidget()
        card.setObjectName('card')
        card.setFixedWidth(350)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(14, 12, 14, 12)
        cl.setSpacing(8)
        self.p_name = QLabel('')
        self.p_name.setWordWrap(True)
        self.p_name.setStyleSheet(f'font-size: 18px; font-weight: 600; color: {NAVY};')
        self.p_sub = QLabel('')
        self.p_sub.setWordWrap(True)
        self.p_sub.setStyleSheet(f'color: {INK_MUTED}; font-size: 13px;')
        self.curve = CurvePreview()
        self.p_data = QGridLayout()
        self.p_data.setHorizontalSpacing(8)
        self.p_data.setVerticalSpacing(0)
        self._data_labels:dict[str, QLabel] = {}
        for k, key in enumerate(('入豆溫', '一爆時間', '下豆溫', '發展時間', '烘焙時間', '入豆重量')):
            caption = QLabel(key)
            caption.setStyleSheet(f'color: #3C4766; font-size: 13px;')
            value = QLabel('--')
            value.setStyleSheet(f'font-family: {MONO_FONT}; font-size: 16px; font-weight: 600; color: {NAVY};')
            # three across, two rows: the key data stays readable in a low window
            self.p_data.addWidget(caption, (k // 3) * 2, k % 3)
            self.p_data.addWidget(value, (k // 3) * 2 + 1, k % 3)
            self._data_labels[key] = value
        self.b_apply = QPushButton('設為背景')
        self.b_apply.setObjectName('primary')
        self.b_apply.clicked.connect(self.apply_selected)
        self.b_other = QPushButton('開啟檔案')
        self.b_other.clicked.connect(self.secondary_action)
        self.b_fav = QPushButton('☆ 設為常用')
        self.b_fav.clicked.connect(self.toggle_favourite)
        self.b_origin = QPushButton('標國家')
        self.b_origin.clicked.connect(self.tag_origin)
        self.b_kg = QPushButton('設公斤數')
        self.b_kg.clicked.connect(self.tag_kg)
        self.b_rename = QPushButton('改名')
        self.b_rename.clicked.connect(self.rename_selected)
        self.b_move = QPushButton('移到資料夾')
        self.b_move.clicked.connect(self.move_to_folder)
        self.b_kind = QPushButton('')
        self.b_kind.clicked.connect(self.switch_kind)
        self.b_delete = QPushButton('刪除')
        self.b_delete.setObjectName('danger')
        self.b_delete.clicked.connect(self.delete_selected)
        self.b_queue = QPushButton('＋ 加入排程')
        self.b_queue.setToolTip('排進今日排程的最後面')
        self.b_queue.clicked.connect(self.queue_selected)
        # the two things done every day stand side by side; everything else is behind 「更多操作」
        main_actions = QHBoxLayout()
        main_actions.setSpacing(8)
        main_actions.addWidget(self.b_apply, 3)
        main_actions.addWidget(self.b_queue, 2)
        self.b_queue.setStyleSheet('font-size: 17px; padding: 8px 6px; min-height: 40px; border-bottom-width: 6px;')
        self.more_menu = QMenu(self)
        more_box = QWidget()
        actions = QGridLayout(more_box)
        actions.setContentsMargins(10, 10, 10, 10)
        actions.setSpacing(8)
        for k, b in enumerate((self.b_other, self.b_origin, self.b_kg, self.b_rename, self.b_move, self.b_kind, self.b_delete)):
            b.setMinimumWidth(150)
            b.clicked.connect(self.more_menu.close)
            actions.addWidget(b, k // 2, k % 2)
        more_action = QWidgetAction(self.more_menu)
        more_action.setDefaultWidget(more_box)
        self.more_menu.addAction(more_action)
        self.b_more = QPushButton('更多操作 ▾')
        self.b_more.setToolTip('開啟檔案、標國家、設公斤數、改名、移到資料夾、移到另一類、刪除')
        self.b_more.clicked.connect(lambda _=False: self.more_menu.exec(self.b_more.mapToGlobal(self.b_more.rect().topLeft())
            - QPoint(0, self.more_menu.sizeHint().height())))
        side_actions = QHBoxLayout()
        side_actions.setSpacing(8)
        side_actions.addWidget(self.b_fav, 1)
        side_actions.addWidget(self.b_more, 1)
        cl.addWidget(self.p_name)
        cl.addWidget(self.p_sub)
        cl.addWidget(self.curve, 1)
        cl.addLayout(self.p_data)
        cl.addLayout(main_actions)
        cl.addLayout(side_actions)

        self.status = QLabel('')
        self.status.setStyleSheet(f'color: #3C4766; font-size: 13px;')
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        close = QPushButton('不選，直接看曲線' if self.embedded else '關閉')
        close.clicked.connect(self.reject)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(close)

        body = QHBoxLayout()
        body.setSpacing(12)
        body.addWidget(self.stack, 1)
        body.addWidget(card)
        inner = QVBoxLayout()
        inner.setContentsMargins(16, 10, 16, 10)
        inner.setSpacing(8)
        inner.addLayout(row)
        inner.addLayout(body, 1)
        inner.addLayout(foot)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(header)
        layout.addLayout(inner, 1)

    # ---------------------------------------------------------------- data

    def _default_folders(self) -> None:
        """First use: start with the folders Artisan already works with."""
        if self.index.data['folders']:
            return
        qmc = self.aw.qmc
        candidates = [str(qmc.autosavepath), os.path.dirname(str(qmc.backgroundpath)) if qmc.backgroundpath else '']
        try:
            candidates.append(self.aw.getDefaultPath())
        except Exception: # pylint: disable=broad-except
            pass
        for folder in candidates:
            if folder and os.path.isdir(folder):
                self.index.add_folder(folder)
        self.index.save()

    def done(self, result:int) -> None:
        if self.embedded:
            # the start page is never closed: a choice made (or none wanted) leads to the chart
            self.aw.dashboard.hide_dashboard()
        else:
            super().done(result)

    def rescan(self) -> None:
        """Reads the registered folders; key data of new or changed files is read from the profiles and cached."""
        paths = self.index.scan()
        entries:list[Entry] = []
        todo = [p for p in paths if self.index.cached_meta(p) is None]
        for n, path in enumerate(todo):
            if n % 5 == 0:
                self.status.setText(f'讀取檔案資料 {n + 1} / {len(todo)}')
                QApplication.processEvents()
            try:
                profile = deserialize(path)
                self.index.store_meta(path, extract_meta(profile) if isinstance(profile, dict) else {})
            except Exception as e: # pylint: disable=broad-except
                _log.debug('%s: %s', path, e)
                self.index.store_meta(path, {})
        for path in paths:
            meta = self.index.cached_meta(path) or {}
            entry = Entry(path, self.index.kind(path), '', '', self.index.kg(path, meta), self.index.favourite(path), meta)
            entry.origin, entry.region = self._place(entry)
            entries.append(entry)
        self.entries = entries
        if todo:
            self.index.save()
        self.refresh()

    def _place(self, e:Entry) -> tuple[str, str]:
        """Country of a file (FUGO sorts by country only; the region level stays unused).
        Roast records nobody tagged are placed by the bean list from their title."""
        origin = self.index.origin(e.path)
        if origin == UNTAGGED and e.kind == RECORD:
            fields = suggest_fields(str(e.meta.get('title', '')) or e.name, None, str(e.meta.get('beans', '')))
            origin = str(fields['country']) or origin
        return origin, NO_REGION

    def _entry(self, path:str) -> Entry|None:
        for e in self.entries:
            if e.path == path:
                return e
        return None

    def _base_filtered(self) -> list[Entry]:
        """Entries of the current tab matching search, date range and the favourites switch, in display order."""
        words = [w for w in self.search.text().lower().split() if w]
        result = [e for e in self.entries if e.kind == self.kind and e.matches(words)]
        if self.fav_only.isChecked():
            result = [e for e in result if e.favourite]
        if self.date_on.isChecked():
            start = datetime.datetime.combine(self.date_from.date().toPyDate(), datetime.time.min).timestamp()
            end = datetime.datetime.combine(self.date_to.date().toPyDate(), datetime.time.max).timestamp()
            result = [e for e in result if start <= e.epoch <= end]
        # default order: backgrounds by name, records newest first; then the order set by hand
        # (the versions of one bean stay together, its standard curve first)
        result.sort(key=(lambda e: group_key(e.name)) if self.kind == BACKGROUND else (lambda e: -e.epoch))
        by_path = {e.path: e for e in result}
        return [by_path[p] for p in self.index.ordered(self.kind, [e.path for e in result])]

    def origin_buttons(self, entries:list[Entry]) -> list[str]:
        """Origins in the order of the origin list; origins found on files only follow, 未分類 is last."""
        present = {e.origin for e in entries}
        ordered = [o for o in self.index.origins() if o in present]
        ordered += sorted(o for o in present if o not in ordered and o != UNTAGGED)
        if UNTAGGED in present:
            ordered.append(UNTAGGED)
        return ordered

    @staticmethod
    def region_buttons(entries:list[Entry]) -> list[str]:
        """Regions in the order of the bean list; others follow, 未分區 is last."""
        present = {e.region for e in entries}
        ordered = [r for r in catalogue_regions() if r in present and r != NO_REGION]
        ordered += sorted(r for r in present if r not in ordered and r != NO_REGION)
        if NO_REGION in present:
            ordered.append(NO_REGION)
        return ordered

    @staticmethod
    def kg_buttons(entries:list[Entry]) -> list[str]:
        groups = {e.kg_group for e in entries}
        return sorted(groups - {NO_KG}, key=kg_sort_key) + ([NO_KG] if NO_KG in groups else [])

    # ---------------------------------------------------------------- display

    def set_kind(self, kind:str) -> None:
        self.kind = kind
        self.tab_bg.setChecked(kind == BACKGROUND)
        self.tab_rec.setChecked(kind == RECORD)
        self.pos_origin = self.pos_region = self.pos_kg = None
        self.pos_bean = None
        self.list_origins.clear()
        self.list_regions.clear()
        self.list_kgs.clear()
        self.sort_column = None
        self.selected = []
        self.refresh()

    def set_mode(self, mode:str) -> None:
        self.mode = mode
        self.mode_pos.setChecked(mode == 'pos')
        self.mode_list.setChecked(mode == 'list')
        self.stack.setCurrentIndex(0 if mode == 'pos' else 1)
        if not self.embedded: # the start page always opens with the large buttons; the window keeps the mode chosen
            self.index.data['mode'] = mode
            self.index.save()
        self.refresh()

    def _date_toggled(self, on:bool) -> None:
        self.date_from.setEnabled(on)
        self.date_to.setEnabled(on)
        self.refresh()

    def refresh(self) -> None:
        base = self._base_filtered()
        if self.mode == 'pos':
            self._refresh_pos(base)
        else:
            self._refresh_list(base)
        self.selected = [p for p in self.selected if any(e.path == p for e in self._shown)]
        self._refresh_preview()
        total = sum(1 for e in self.entries if e.kind == self.kind)
        folders = len(self.index.folders())
        self.status.setText(f'顯示 {len(self._shown)} 個，共 {total} 個{"背景曲線" if self.kind == BACKGROUND else "烘焙紀錄"}　｜　{folders} 個資料夾'
            + ('' if folders else '　請先按「資料夾」加入存放 .alog 的資料夾'))

    @staticmethod
    def _clear(layout:Any) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _crumb(self, text:str, enabled:bool, target:tuple[str|None, str|None, str|None]) -> None:
        if self.crumbs.count():
            self.crumbs.addWidget(QLabel('›'))
        b = QPushButton(text)
        b.setObjectName('crumb')
        b.setEnabled(enabled)
        b.clicked.connect(lambda _=False, t=target: self._go(t[0], t[1], t[2]))
        self.crumbs.addWidget(b)

    def _columns(self, tile_width:int) -> int:
        """Tiles per row fitting the width at hand."""
        return max(1, (self.stack.width() - 8) // tile_width)

    def _fit(self, tile_width:int) -> int:
        """Width of a tile so that the tiles of a row fill it (never wider than the room there is)."""
        columns = self._columns(tile_width)
        return max(120, (self.stack.width() - 12 - 12 * (columns - 1)) // columns)

    def resizeEvent(self, event:Any) -> None:
        super().resizeEvent(event)
        if not hasattr(self, 'stack') or not hasattr(self, 'entries'):
            return # still being built
        columns = (self._fit(212), self._fit(262))
        if self.mode == 'pos' and columns != self._laid_out:
            self._laid_out = columns   # only when another number of tiles fits a row
            QTimer.singleShot(0, self.refresh)

    def _go(self, origin:str|None, region:str|None = None, kg:str|None = None) -> None:
        self.pos_origin, self.pos_region, self.pos_kg = origin, region, kg
        self.pos_bean = None
        self.selected = []
        self.refresh()

    def _open_bean(self, key:str) -> None:
        self.pos_bean = key
        self.selected = []
        self.refresh()

    @staticmethod
    def _delta(value:Any, reference:Any, as_time:bool) -> str:
        """Difference to the reference batch, in brackets; '' if the same or unknown."""
        try:
            if value is None or reference is None:
                return ''
            d = float(value) - float(reference)
            if as_time:
                d = round(d)
                return '' if d == 0 else f"（{'+' if d > 0 else '−'}{abs(d) // 60:d}:{abs(d) % 60:02d}）"
            d = round(d, 1)
            return '' if d == 0 else f"（{'+' if d > 0 else '−'}{abs(d):g}°）"
        except Exception: # pylint: disable=broad-except
            return ''

    def _batch_text(self, e:Entry, reference:Entry|None) -> str:
        """What the tile of one batch of a bean shows: which batch, when, and the values that tell batches apart.
        Behind a value, in brackets, how far it is from the first batch of the list."""
        parsed = parse_name(e.name)
        version = str(parsed['version']) if parsed is not None else split_version(e.name)[1]
        m = e.meta
        r = reference.meta if reference is not None and reference is not e else {}
        def temp(key:str) -> str:
            v = m.get(key)
            return '--' if v is None else f'{float(v):.1f}°' + self._delta(v, r.get(key), False)
        def clock(key:str) -> str:
            v = m.get(key)
            return format_seconds(v) + (self._delta(v, r.get(key), True) if v else '')
        return '\n'.join([
            ('★ ' if e.favourite else '') + (version or '原版') + '　' + e.date_text[:10],
            f"入豆 {temp('charge_bt')}　一爆 {clock('fcs')}",
            f"下豆 {temp('drop_bt')}　總 {clock('drop_time')}",
            f"發展 {clock('dev')}"])

    def _tile_name(self, e:Entry, full:bool, bean_only:bool = False) -> str:
        """What a file tile shows: below a country and a weight only the bean (and version), cut with … if too long."""
        name = e.name.replace('_', ' ')
        if not full:
            parsed = parse_name(e.name)
            if parsed is not None:
                name = ' '.join(x for x in (str(parsed['bean']), '' if bean_only else str(parsed['version'])) if x)
            elif bean_only:
                name = split_version(e.name)[0].replace('_', ' ')
        font = QFont(self.font())
        font.setPixelSize(17)
        font.setWeight(QFont.Weight.DemiBold)
        metrics = QFontMetrics(font)
        return metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, self._fit(262) - 28)

    def _tile(self, text:str, sub:str, width:int = 200, height:int = 110) -> DragTile:
        b = DragTile(f'{text}\n{sub}' if sub else text)
        b.setObjectName('tile')
        b.setFixedSize(width, height)
        return b

    def _refresh_pos(self, base:list[Entry]) -> None:
        """Large buttons: country -> region -> kg -> files. A level with a single choice is skipped."""
        self._clear(self.crumbs)
        self._clear(self.tile_grid)
        self._tiles = {}
        searching = bool(self.search.text().strip()) or self.fav_only.isChecked() or self.date_on.isChecked()
        choices:list[tuple[str, str, tuple[str|None, str|None, str|None]]] = []   # buttons of a level: text, sub text, target
        files:list[Entry]|None = None
        batches:dict[str, list[Entry]] = {}
        comparing:list[Entry]|None = None
        if self.kind == RECORD and not searching:
            self._refresh_records(base)   # the roast records are looked up by day
            return
        if searching:
            self._crumb('搜尋結果', False, (None, None, None))   # a search shows its hits directly, whatever the level
            files = base
        elif self.pos_origin is None:
            self._crumb('選國家', False, (None, None, None))
            favourites = [e for e in base if e.favourite]
            if favourites:
                choices.append((FAVOURITES, f'{len(favourites)} 個', (FAVOURITES, None, None)))
            for origin in self.origin_buttons(base):
                choices.append((origin, f'{sum(1 for e in base if e.origin == origin)} 個', (origin, None, None)))
        elif self.pos_origin == FAVOURITES:
            self._crumb('選國家', True, (None, None, None))
            self._crumb(FAVOURITES, False, (FAVOURITES, None, None))
            files = [e for e in base if e.favourite]
        else:
            in_origin = [e for e in base if e.origin == self.pos_origin]
            region_choices = self.region_buttons(in_origin)
            region = self.pos_region if self.pos_region is not None else (region_choices[0] if len(region_choices) == 1 else None)
            in_region = [e for e in in_origin if e.region == region]
            kg_choices = self.kg_buttons(in_region)
            kg = None if region is None else (self.pos_kg if self.pos_kg is not None else (kg_choices[0] if len(kg_choices) == 1 else None))
            self._crumb('選國家', True, (None, None, None))
            self._crumb(self.pos_origin, region is not None and len(region_choices) > 1, (self.pos_origin, None, None))
            if region is None:
                for r in region_choices:
                    choices.append((r, f'{sum(1 for e in in_origin if e.region == r)} 個', (self.pos_origin, r, None)))
            else:
                if len(region_choices) > 1 or region != NO_REGION:
                    self._crumb(region, kg is not None and len(kg_choices) > 1, (self.pos_origin, region, None))
                if kg is None:
                    for g in kg_choices:
                        choices.append((g, f'{sum(1 for e in in_region if e.kg_group == g)} 個', (self.pos_origin, region, g)))
                else:
                    files = [e for e in in_region if e.kg_group == kg]
                    # the batches/versions of one bean are one button; tapped, they are shown side by side
                    for e in files:
                        batches.setdefault(group_key(e.name)[0], []).append(e)
                    if self.pos_bean is not None and len(batches.get(self.pos_bean, [])) < 2:
                        self.pos_bean = None   # the last but one batch was deleted or moved
                    self._crumb(kg, self.pos_bean is not None, (self.pos_origin, region, kg))
                    if self.pos_bean is not None:
                        comparing = batches[self.pos_bean]
                        self._crumb(self._tile_name(comparing[0], False, True), False, (self.pos_origin, region, kg))
        self.crumbs.addStretch(1)
        if files is None:
            self._shown = []
            for k, (text, sub, target) in enumerate(choices):
                tile = self._tile(text, sub, self._fit(212))
                tile.clicked.connect(lambda _=False, t=target: self._go(t[0], t[1], t[2]))
                self.tile_grid.addWidget(tile, k // self._columns(212), k % self._columns(212))
            if not choices:
                self.tile_grid.addWidget(QLabel('沒有檔案。請按「資料夾」加入存放 .alog 的資料夾。'), 0, 0)
        elif comparing is not None:
            self._shown = comparing
            for k, e in enumerate(comparing):
                tile = self._tile(self._batch_text(e, comparing[0]), '', self._fit(262), 140)
                tile.setCheckable(True)
                tile.setChecked(e.path in self.selected)
                tile.setStyleSheet('font-size: 15px; padding: 2px 6px;')
                tile.setToolTip(e.name)
                tile.drag_path = e.path if self.kind == BACKGROUND else ''   # can be dragged onto the schedule
                tile.clicked.connect(lambda _=False, p=e.path: self._select([p]))
                self.tile_grid.addWidget(tile, k // self._columns(262), k % self._columns(262))
                self._tiles[e.path] = tile
        else:
            cells:list[tuple[Entry, list[Entry]]] = []   # a file, or the first of the batches of a bean
            seen:set[str] = set()
            for e in files:
                group = batches.get(group_key(e.name)[0], [e])
                if len(group) > 1:
                    if group_key(e.name)[0] not in seen:
                        seen.add(group_key(e.name)[0])
                        cells.append((group[0], group))
                else:
                    cells.append((e, [e]))
            self._shown = [e for e, group in cells if len(group) == 1]
            for k, (e, group) in enumerate(cells):
                if len(group) > 1:
                    tile = self._tile(self._tile_name(e, False, True), f'{len(group)} 個批次　點進去比較', self._fit(262), 88)
                    tile.setStyleSheet('font-size: 17px; padding: 2px 6px;')
                    tile.clicked.connect(lambda _=False, key=group_key(e.name)[0]: self._open_bean(key))
                    self.tile_grid.addWidget(tile, k // self._columns(262), k % self._columns(262))
                    continue
                sub = ' ・ '.join(x for x in ((e.kg_group if e.kg is not None else ''), e.date_text[:10] if self.kind == RECORD else
                    format_seconds(e.meta.get('drop_time'))) if x and x != '--:--')
                tile = self._tile(('★ ' if e.favourite else '') + self._tile_name(e, searching), sub, self._fit(262), 88)
                tile.setCheckable(True)
                tile.setChecked(e.path in self.selected)
                tile.setStyleSheet('font-size: 17px; padding: 2px 6px;')
                tile.setToolTip(e.name)
                tile.drag_path = e.path if self.kind == BACKGROUND else ''   # can be dragged onto the schedule
                tile.clicked.connect(lambda _=False, p=e.path: self._select([p]))
                self.tile_grid.addWidget(tile, k // self._columns(262), k % self._columns(262))
                self._tiles[e.path] = tile
            if not files:
                self.tile_grid.addWidget(QLabel('沒有符合的檔案'), 0, 0)
        self.pos_hint.setText('括號是跟第一個批次的差異。點一個看曲線，再按右邊的按鈕。' if comparing is not None else
            ('點檔案看預覽，再按右邊的按鈕；也可以直接拖到左邊的排程。' if files is not None else '點一下往下一層。'))
        self._update_move_buttons()

    WEEKDAYS: Final[str] = '一二三四五六日'

    def _refresh_records(self, base:list[Entry]) -> None:
        """Roast records by day: the days, newest first; a day shows its roasts in the order they were roasted,
        each with the time, the bean and the batch number."""
        days:dict[str, list[Entry]] = {}
        for e in base:
            days.setdefault(e.date_text[:10] or '沒有日期', []).append(e)
        day = self.pos_origin if self.pos_origin in days else None
        self._crumb('選日期', day is not None, (None, None, None))
        if day is None:
            self._shown = []
            this_year = datetime.date.today().year
            for k, key in enumerate(sorted(days, reverse=True)):
                try:
                    d = datetime.date.fromisoformat(key)
                    text = (f'{d.month}/{d.day}' if d.year == this_year else f'{d.year}/{d.month}/{d.day}') + f'（{self.WEEKDAYS[d.weekday()]}）'
                except ValueError:
                    text = key
                beans = len({self._record_bean(e) for e in days[key]})
                tile = self._tile(text, f'{len(days[key])} 鍋　{beans} 款豆', self._fit(212))
                tile.clicked.connect(lambda _=False, t=key: self._go(t, None, None))
                self.tile_grid.addWidget(tile, k // self._columns(212), k % self._columns(212))
            if not days:
                self.tile_grid.addWidget(QLabel('還沒有烘焙紀錄。烘完下豆後會自動存檔（設定 ▾ → 自動存檔命名）。'), 0, 0)
            self.pos_hint.setText('點一天看那天烘的每一鍋。')
        else:
            self._crumb(day, False, (day, None, None))
            files = sorted(days[day], key=lambda e: e.epoch)
            self._shown = files
            seen:dict[str, int] = {}
            for k, e in enumerate(files):
                bean = self._record_bean(e)
                seen[bean] = seen.get(bean, 0) + 1   # the how-manieth roast of this bean that day
                again = f'　第 {seen[bean]} 鍋' if sum(1 for x in files if self._record_bean(x) == bean) > 1 else ''
                font = QFont(self.font())
                font.setPixelSize(17)
                font.setWeight(QFont.Weight.DemiBold)
                name = QFontMetrics(font).elidedText(f'{e.date_text[11:]}　{bean}', Qt.TextElideMode.ElideRight, self._fit(262) - 28)
                sub = ' ・ '.join(x for x in (str(e.meta.get('batch') or ''), e.kg_group if e.kg is not None else '',
                    format_seconds(e.meta.get('drop_time'))) if x and x != '--:--') + again
                tile = self._tile(('★ ' if e.favourite else '') + name, sub, self._fit(262), 88)
                tile.setCheckable(True)
                tile.setChecked(e.path in self.selected)
                tile.setStyleSheet('font-size: 17px; padding: 2px 6px;')
                tile.setToolTip(e.name)
                tile.clicked.connect(lambda _=False, p=e.path: self._select([p]))
                self.tile_grid.addWidget(tile, k // self._columns(262), k % self._columns(262))
                self._tiles[e.path] = tile
            self.pos_hint.setText('依烘焙時間排列。點一鍋看曲線；可設為背景、開啟或刪除。')
        self.crumbs.addStretch(1)
        self._update_move_buttons()

    @staticmethod
    def _record_bean(e:Entry) -> str:
        """The bean a roast record is of: the title it was saved with, else what its file name says."""
        title = plain_text(e.meta.get('title')).strip()   # (lists read earlier may still hold it escaped)
        if title and title != 'Roaster Scope':
            return title
        parts = [x for x in e.name.split('_') if x and not re.fullmatch(r'[\d-]+|#?\d+', x)]
        return parts[0] if parts else e.name

    def _refresh_list(self, base:list[Entry]) -> None:
        # quick buttons: country, region, kg (each row can hold several choices)
        def chips(layout:Any, caption:str, values:list[str], chosen:set[str]) -> None:
            self._clear(layout)
            layout.addWidget(QLabel(caption))
            chosen &= set(values)
            for value in values:
                chip = QPushButton(value)
                chip.setObjectName('chip')
                chip.setCheckable(True)
                chip.setChecked(value in chosen)
                chip.toggled.connect(lambda on, v=value, group=chosen: self._chip(group, v, on))
                layout.addWidget(chip)
            layout.addStretch(1)
        chips(self.origin_chips, '國家', self.origin_buttons(base), self.list_origins)
        in_country = [e for e in base if not self.list_origins or e.origin in self.list_origins]
        in_origin = [e for e in in_country if not self.list_regions or e.region in self.list_regions]
        chips(self.kg_chips, '公斤', self.kg_buttons(in_origin), self.list_kgs)
        shown = [e for e in in_origin if not self.list_kgs or e.kg_group in self.list_kgs]
        columns = self.BACKGROUND_COLUMNS if self.kind == BACKGROUND else self.RECORD_COLUMNS
        rows = [(e, self._row(e)) for e in shown]
        if self.sort_column is not None and self.sort_column < len(columns):
            rows.sort(key=lambda r: r[1][self.sort_column or 0][1], reverse=self.sort_descending)
        self._shown = [e for e, _ in rows]
        self.table.blockSignals(True)
        self.table.clear()
        self.table.setColumnCount(len(columns))
        marks = ['' if c != self.sort_column else (' ▼' if self.sort_descending else ' ▲') for c in range(len(columns))]
        self.table.setHorizontalHeaderLabels([name + marks[c] for c, name in enumerate(columns)])
        self.table.setRowCount(len(rows))
        for r, (e, cells) in enumerate(rows):
            for c, (text, _key) in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, e.path)
                if c == 0:
                    item.setToolTip(e.path)
                self.table.setItem(r, c, item)
            if e.path in self.selected:
                for c in range(len(columns)):
                    cell = self.table.item(r, c)
                    if cell is not None:
                        cell.setSelected(True)
        hh = self.table.horizontalHeader()
        if hh is not None:
            hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            hh.setStretchLastSection(True)
        self.table.blockSignals(False)
        self.list_hint.setText('點欄位標題可排序。可按住 Ctrl 或 Shift 一次選多個檔案再標產區。' if self.sort_column is not None
            else '目前是自訂順序：選一個檔案後按上移／下移。點欄位標題可改用欄位排序。')
        self._update_move_buttons()

    def _row(self, e:Entry) -> list[tuple[str, Any]]:
        """Cells of a table row as (text, sort key)."""
        duration = e.meta.get('drop_time')
        kg_text = '' if e.kg is None else f'{e.kg:g} kg'
        if self.kind == BACKGROUND:
            return [(e.name, e.name.lower()), (e.origin, e.origin), (e.kg_group, kg_sort_key(e.kg_group)),
                (format_seconds(duration), duration or 0), (e.date_text[:10], e.epoch), ('★' if e.favourite else '', not e.favourite)]
        title = plain_text(e.meta.get('title')) or e.name
        batch = str(e.meta.get('batch', ''))
        return [(e.date_text, e.epoch), (title, title.lower()), (batch, batch), (kg_text, e.kg or 0),
            (format_seconds(duration), duration or 0), (e.origin, e.origin),
            (str(e.meta.get('notes', '')), str(e.meta.get('notes', '')))]

    def _chip(self, group:set[str], value:str, on:bool) -> None:
        if on:
            group.add(value)
        else:
            group.discard(value)
        self.refresh()

    def _header_clicked(self, column:int) -> None:
        if self.sort_column == column:
            self.sort_descending = not self.sort_descending
        else:
            self.sort_column, self.sort_descending = column, False
        self.refresh()

    def _manual_order(self) -> None:
        self.sort_column = None
        self.refresh()

    def _table_selection(self) -> None:
        paths:list[str] = []
        for item in self.table.selectedItems():
            path = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(path, str) and path not in paths:
                paths.append(path)
        self.selected = paths
        self._refresh_preview()
        self._update_move_buttons()

    def _select(self, paths:list[str]) -> None:
        self.selected = paths
        for path, tile in self._tiles.items():
            tile.setChecked(path in paths)
        self._refresh_preview()
        self._update_move_buttons()

    def _update_move_buttons(self) -> None:
        one = len(self.selected) == 1 and any(e.path == self.selected[0] for e in self._shown)
        manual = self.mode == 'pos' or self.sort_column is None
        for b in (self.pos_earlier, self.pos_later, self.list_up, self.list_down):
            b.setEnabled(one and manual)
        self.list_manual.setVisible(self.sort_column is not None)
        self.pos_delete.setEnabled(bool(self.selected))

    def _refresh_preview(self) -> None:
        entries = [e for e in (self._entry(p) for p in self.selected) if e is not None]
        one = entries[0] if len(entries) == 1 else None
        is_bg = self.kind == BACKGROUND
        self.b_apply.setText('設為背景')
        self.b_other.setText('開啟檔案')
        self.b_kind.setText('移到「烘焙紀錄」' if is_bg else '移到「背景曲線」')
        for b in (self.b_apply, self.b_other, self.b_rename):
            b.setEnabled(one is not None)
        self.b_queue.setEnabled(bool(entries) and is_bg)
        self.b_queue.setVisible(queue_hook is not None)
        for b in (self.b_fav, self.b_origin, self.b_kg, self.b_move, self.b_kind, self.b_delete):
            b.setEnabled(bool(entries))
        self.b_fav.setText('★ 取消常用' if entries and all(e.favourite for e in entries) else '☆ 設為常用')
        if one is None:
            self.p_name.setText(f'已選 {len(entries)} 個檔案' if entries else '尚未選取')
            self.p_sub.setText('可一次標產區、設公斤數、設為常用、移動或刪除。' if entries else '')
            self.curve.set_points({'t': [], 'bt': [], 'et': []})
            for label in self._data_labels.values():
                label.setText('--')
            return
        meta = one.meta
        unit = '°' + str(meta.get('unit', 'C'))
        self.p_name.setText(('★ ' if one.favourite else '') + one.name)
        sub = [one.origin, one.kg_group, one.date_text]
        if one.kind == RECORD:   # a record tells the bean it is of, first of all
            sub = [self._record_bean(one), one.kg_group if one.kg is not None else '', one.date_text]
        if meta.get('batch'):
            sub.insert(0, str(meta['batch']))
        if meta.get('beans'):
            sub.append(plain_text(meta['beans']))
        self.p_sub.setText('　'.join(s for s in sub if s))
        def temp(v:Any) -> str:
            return '--' if v is None else f'{float(v):.1f}{unit}'
        self._data_labels['入豆溫'].setText(temp(meta.get('charge_bt')))
        self._data_labels['一爆時間'].setText(format_seconds(meta.get('fcs')))
        self._data_labels['下豆溫'].setText(temp(meta.get('drop_bt')))
        self._data_labels['發展時間'].setText(format_seconds(meta.get('dev')))
        self._data_labels['烘焙時間'].setText(format_seconds(meta.get('drop_time')))
        self._data_labels['入豆重量'].setText('--' if one.kg is None else f'{one.kg:g} kg')
        try:
            profile = deserialize(one.path)
            self.curve.set_points(curve_points(profile) if isinstance(profile, dict) else {'t': [], 'bt': [], 'et': []})
        except Exception as e: # pylint: disable=broad-except
            _log.debug(e)
            self.curve.set_points({'t': [], 'bt': [], 'et': []})

    # ---------------------------------------------------------------- actions

    def _selected_entries(self) -> list[Entry]:
        return [e for e in (self._entry(p) for p in self.selected) if e is not None]

    def _changed(self, keep:list[str]|None = None) -> None:
        self.index.save()
        if keep is not None:
            self.selected = keep
        for e in self.entries:
            e.kind = self.index.kind(e.path)
            e.origin, e.region = self._place(e)
            e.kg = self.index.kg(e.path, e.meta)
            e.favourite = self.index.favourite(e.path)
        self.refresh()

    def apply_selected(self) -> None:
        """Sets the selected file as background through Artisan's own loader."""
        entries = self._selected_entries()
        if len(entries) != 1:
            return
        path = entries[0].path
        if self.aw.qmc.flagstart and QMessageBox.question(self, '設為背景', '正在記錄烘焙中，確定要換背景曲線？') \
                != QMessageBox.StandardButton.Yes:
            return
        try:
            self.aw.loadbackgroundRedraw(path, False, True)
            self.aw.sendmessage(f'背景曲線：{entries[0].name}')
            self.accept()
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
            QMessageBox.warning(self, '設為背景', f'無法載入：{e}')

    def queue_selected(self) -> None:
        """Adds the selected background curves to the roast schedule (artisanlib/fugo_schedule.py)."""
        entries = [e for e in self._selected_entries() if e.kind == BACKGROUND]
        if entries and queue_hook is not None:
            for e in entries:
                queue_hook(e.path)
            self.aw.sendmessage('已加入排程：' + '、'.join(e.name for e in entries))

    def secondary_action(self) -> None:
        """Opens the selected file as the current profile (Artisan asks to save unsaved data itself)."""
        entries = self._selected_entries()
        if len(entries) != 1:
            return
        if self.aw.qmc.flagon:
            QMessageBox.information(self, '開啟檔案', '監看或記錄中不能開啟檔案，請先停止。')
            return
        try:
            self.aw.loadFile(entries[0].path)
            self.accept()
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
            QMessageBox.warning(self, '開啟檔案', f'無法開啟：{e}')

    def toggle_favourite(self) -> None:
        entries = self._selected_entries()
        value = not all(e.favourite for e in entries)
        for e in entries:
            self.index.set_favourite(e.path, value)
        self._changed()

    def tag_origin(self) -> None:
        """Sets country and region of the selected files (kept in the index, the files are not touched)."""
        entries = self._selected_entries()
        if not entries:
            return
        proposal = suggest_fields(entries[0].name, entries[0].kg, str(entries[0].meta.get('title', '')), str(entries[0].meta.get('beans', '')))
        choices = self.index.origins() + [UNTAGGED]
        current = entries[0].origin if entries[0].origin != UNTAGGED else (str(proposal['country']) or UNTAGGED)
        if current not in choices:
            choices.insert(0, current)
        origin, ok = QInputDialog.getItem(self, '標國家', f'{len(entries)} 個檔案的國家（可直接打新的）', choices, choices.index(current), True)
        if not ok:
            return
        for e in entries:
            self.index.set_origin(e.path, origin.strip() or None)
        self._changed()

    def tag_kg(self) -> None:
        entries = self._selected_entries()
        if not entries:
            return
        kg, ok = QInputDialog.getDouble(self, '設公斤數', f'{len(entries)} 個檔案的公斤數（填 0 = 改回自動判斷）', entries[0].kg or 0, 0, 100, 1)
        if ok:
            for e in entries:
                self.index.set_kg(e.path, kg if kg > 0 else None)
            self._changed()

    def switch_kind(self) -> None:
        target = RECORD if self.kind == BACKGROUND else BACKGROUND
        for e in self._selected_entries():
            self.index.set_kind(e.path, target)
        self._changed([])

    def move_selected(self, delta:int) -> None:
        if len(self.selected) != 1:
            return
        self.index.move(self.kind, [e.path for e in self._shown], self.selected[0], delta)
        self.index.save()
        self.refresh()

    def _follow_background(self, old:str, new:str) -> None:
        """A renamed or moved file that is the loaded background keeps being the background."""
        if self.aw.qmc.backgroundpath and norm(str(self.aw.qmc.backgroundpath)) == norm(old):
            self.aw.qmc.backgroundpath = new

    def rename_selected(self) -> None:
        entries = self._selected_entries()
        if len(entries) != 1:
            return
        e = entries[0]
        name, ok = QInputDialog.getText(self, '改名', '新的檔名', text=e.name)
        if not ok or not name.strip() or name.strip() == e.name:
            return
        try:
            new = self.index.rename(e.path, name)
        except Exception as ex: # pylint: disable=broad-except
            QMessageBox.warning(self, '改名', str(ex))
            return
        self._follow_background(e.path, new)
        e.path = new
        self._changed([new])

    def move_to_folder(self) -> None:
        entries = self._selected_entries()
        if not entries:
            return
        folder = QFileDialog.getExistingDirectory(self, '移到資料夾', os.path.dirname(entries[0].path))
        if not folder:
            return
        errors:list[str] = []
        moved:list[str] = []
        for e in entries:
            try:
                new = self.index.move_file(e.path, folder)
                self._follow_background(e.path, new)
                e.path = new
                moved.append(new)
            except Exception as ex: # pylint: disable=broad-except
                errors.append(str(ex))
        inside = any(norm(folder) == norm(f) or norm(folder).startswith(norm(f) + os.sep) for f in self.index.folders())
        if not inside:
            self.index.add_folder(folder)
        if errors:
            QMessageBox.warning(self, '移到資料夾', '\n'.join(errors))
        self.index.save()
        self.selected = moved
        self.rescan()

    def delete_selected(self) -> None:
        entries = self._selected_entries()
        if not entries:
            return
        names = '\n'.join(e.name for e in entries[:8]) + ('\n…' if len(entries) > 8 else '')
        box = QMessageBox(QMessageBox.Icon.Warning, '刪除檔案', f'把這 {len(entries)} 個檔案丟到資源回收筒？\n\n{names}',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, self)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        if box.exec() != QMessageBox.StandardButton.Yes:
            return
        failed:list[str] = []
        for e in entries:
            if QFile.moveToTrash(e.path):
                self.index.forget(e.path)
            else:
                failed.append(e.name)
        if failed:
            QMessageBox.warning(self, '刪除檔案', '這些檔案無法丟到資源回收筒，沒有刪除：\n' + '\n'.join(failed))
        self.index.save()
        self.selected = []
        self.rescan()

    def tidy_names(self) -> None:
        dialog = RenameDialog(self, self.index, [e for e in self.entries if e.kind == BACKGROUND])
        dialog.exec()
        if dialog.renamed:
            for old, new in dialog.renamed:
                self._follow_background(old, new)
            self.selected = []
            self.rescan()

    def rebuild_integrals(self) -> None:
        """The list of bean and exhaust temperature integrals worked out anew from every roast record."""
        from artisanlib.fugo_kvalue import rebuild_log   # pylint: disable=import-outside-toplevel
        folder = str(self.aw.qmc.autosavepath or '')
        if not folder or not os.path.isdir(folder):
            QMessageBox.information(self, '重算積分紀錄', '還沒有設定烘焙紀錄的資料夾（設定 ▾ → 自動存檔命名）。')
            return
        try:
            def targets(profile:dict[str, Any]) -> dict[str, Any]|None:
                # a record does not hold its targets: those of the background curve it was roasted with, as they are now
                from artisanlib.fugo_roastplan import read_file_params   # pylint: disable=import-outside-toplevel
                background = plain_text(profile.get('backgroundpath'))
                return read_file_params(background) if background else None
            path, count = rebuild_log(folder, deserialize, targets)
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)
            QMessageBox.warning(self, '重算積分紀錄', f'做不出來：{e}\n如果這個檔正用 Excel 開著，請先關掉再試。')
            return
        QMessageBox.information(self, '重算積分紀錄', f'已從 {count} 鍋烘焙紀錄算出：\n{path}\n\n'
            '每一鍋一列，分三段（回溫後固定段、重新大火到一爆、一爆到下豆）的升溫率、曲率和對目標的誤差。\n可以用 Excel 開。')

    def manage_origins(self) -> None:
        OriginsDialog(self, self.index).exec()
        self._changed()

    def autosave_naming(self) -> None:
        AutosaveDialog(self, self.aw).exec()

    def manage_folders(self) -> None:
        current = self.index.folders()
        text = '目前掃描的資料夾（含子資料夾）：\n\n' + ('\n'.join(current) if current else '（還沒有）')
        box = QMessageBox(QMessageBox.Icon.NoIcon, '資料夾', text, QMessageBox.StandardButton.Close, self)
        add = box.addButton('加入資料夾', QMessageBox.ButtonRole.ActionRole)
        remove = box.addButton('移除一個', QMessageBox.ButtonRole.ActionRole)
        rescan = box.addButton('重新掃描', QMessageBox.ButtonRole.ActionRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is add:
            folder = QFileDialog.getExistingDirectory(self, '加入資料夾')
            if folder:
                self.index.add_folder(folder)
        elif clicked is remove and current:
            folder, ok = QInputDialog.getItem(self, '移除資料夾', '不再掃描這個資料夾（檔案不會刪除）', current, 0, False)
            if ok:
                self.index.remove_folder(folder)
        elif clicked is not rescan:
            return
        self.index.save()
        self.rescan()


def open_file_manager(aw:'ApplicationWindow') -> None:
    try:
        FileManagerDialog(aw).exec()
    except Exception as e: # pylint: disable=broad-except
        _log.exception(e)
        QMessageBox.warning(aw, '檔案管理', f'檔案管理視窗無法開啟：{e}')


_start_page:FileManagerDialog|None = None # module level reference keeps the start page alive

def install_start_page(aw:'ApplicationWindow') -> None:
    """Artisan's start page (quick links, sponsor, artisan.plus login) is replaced by the bean picker of the
    file manager: wherever Artisan would show its dashboard the picker is shown. Artisan's dashboard itself
    stays untouched as page 1 of aw.stack; the picker is added as a further page."""
    global _start_page # pylint: disable=global-statement
    try:
        page = FileManagerDialog(aw, embedded=True)
        page.setWindowFlags(Qt.WindowType.Widget)
        index = aw.stack.addWidget(page)
        _start_page = page

        def redirect(current:int) -> None:
            if current == 1:
                page.pos_origin = page.pos_region = page.pos_kg = page.pos_bean = None  # start at the countries again
                page.selected = []
                page.search.clear()
                page.rescan()
                page.set_mode('pos')
                aw.stack.setCurrentIndex(index)
        aw.stack.currentChanged.connect(redirect)
        # Artisan's dashboard/chart toggle must lead from the picker back to the chart
        aw.dashboard.dashboard_active = lambda: aw.stack.currentIndex() in {1, index} # type: ignore[method-assign]
        redirect(aw.stack.currentIndex())
    except Exception as e: # pylint: disable=broad-except
        _log.exception(e)
