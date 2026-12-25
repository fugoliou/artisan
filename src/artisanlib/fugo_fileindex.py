#
# ABOUT
# FUGO CAFFE modification of Artisan (Coffed 5kg):
#   requirement 4  file manager, data layer (no GUI code in here)
#
# Reads key data of .alog profiles and keeps the FUGO tags (origin, kg, favourite, order) in an
# index file of its own inside Artisan's data directory. The .alog files are never modified.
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

import json
import logging
import os
import re
import shutil
from typing import Any, Final

from artisanlib.fugo_beans import NO_REGION, countries, match_beans, match_place, parse_name

_log: Final[logging.Logger] = logging.getLogger(__name__)

INDEX_FILENAME: Final[str] = 'fugo_file_index.json'
UNTAGGED: Final[str] = '未分類'     # origin of files without an origin tag
NO_KG: Final[str] = '未設定'        # kg group of files without any weight information
BACKGROUND: Final[str] = 'background'
RECORD: Final[str] = 'record'
MAX_DEPTH: Final[int] = 3          # sub folder levels scanned below a registered folder

# auto saved roast records are named <batch>_<yy-MM-dd>_<hhmm> by Artisan
_RECORD_NAME: Final[re.Pattern[str]] = re.compile(r'\d\d-\d\d-\d\d_\d{4}')
_KG_IN_NAME: Final[re.Pattern[str]] = re.compile(r'(\d+(?:\.\d+)?)\s*(?:kg|公斤)', re.IGNORECASE)


def norm(path:str) -> str:
    return os.path.normcase(os.path.abspath(path))

def suggest_origin(*texts:str) -> str|None:
    """Country suggested by the bean list for the given texts (file name, title, beans)."""
    hay = ' '.join(t for t in texts if t)
    candidates = match_beans(hay)
    if candidates and len({c.country for c in candidates}) == 1:
        return candidates[0].country
    return match_place(hay)[0] or None

def weight_in_kg(weight:Any) -> float|None:
    """Green weight of Artisan's weight entry [in, out, unit] in kg."""
    try:
        amount = float(weight[0])
        unit = str(weight[2]).strip().lower()
    except Exception: # pylint: disable=broad-except
        return None
    if amount <= 0:
        return None
    factor = {'g': 0.001, 'kg': 1.0, 'lb': 0.45359237, 'oz': 0.028349523125}.get(unit)
    return None if factor is None else amount * factor

def kg_from_name(name:str) -> float|None:
    m = _KG_IN_NAME.search(name)
    return float(m.group(1)) if m else None

def kg_label(kg:float|None) -> str:
    """Group a weight falls into: the nearest full kg (below 0.75 kg the nearest 100 g).
    A weight given in half kilos (2.5, 5.5) is a batch size of its own and is kept as it is."""
    if kg is None or kg <= 0:
        return NO_KG
    if kg < 0.75:
        return f'{round(kg, 1):g}kg'
    halves = round(kg * 2)
    if abs(kg * 2 - halves) < 0.02:
        return f'{halves / 2:g}kg'
    return f'{int(kg + 0.5):d}kg'

def kg_sort_key(label:str) -> float:
    try:
        return float(label[:-2])
    except ValueError:
        return 1e9

def guess_kind(filename:str) -> str:
    return RECORD if _RECORD_NAME.search(os.path.basename(filename)) else BACKGROUND

def format_seconds(seconds:float|None) -> str:
    if seconds is None or seconds <= 0:
        return '--:--'
    s = round(seconds)
    return f'{s // 60:02d}:{s % 60:02d}'

def plain_text(text:Any) -> str:
    """Artisan writes texts into its files with the characters beyond ASCII escaped (\\u82b1\\u9b41 for 花魁):
    the text as it reads."""
    text = str(text or '')
    if '\\' in text and text.isascii():
        try:
            return text.encode('ascii').decode('unicode_escape')
        except Exception: # pylint: disable=broad-except
            return text
    return text


def extract_meta(profile:dict[str, Any]) -> dict[str, Any]:
    """Key data of a profile as shown in the lists and the preview."""
    meta:dict[str, Any] = {}
    meta['title'] = plain_text(profile.get('title', ''))
    meta['beans'] = plain_text(profile.get('beans', '')).split('\n')[0]
    meta['notes'] = plain_text(profile.get('roastingnotes', '')).replace('\n', ' ')[:200]
    meta['kg'] = weight_in_kg(profile.get('weight'))
    nr = profile.get('roastbatchnr', 0) or 0
    meta['batch'] = f"{profile.get('roastbatchprefix', '') or ''}{nr}" if nr else ''
    meta['epoch'] = float(profile.get('roastepoch', 0) or 0)
    meta['date'] = str(profile.get('roastisodate', '') or '')
    meta['unit'] = str(profile.get('mode', 'C') or 'C')
    charge_bt = fcs = drop_bt = drop_time = None
    computed = profile.get('computed')
    if isinstance(computed, dict):
        charge_bt = computed.get('CHARGE_BT')
        fcs = computed.get('FCs_time')
        drop_bt = computed.get('DROP_BT')
        drop_time = computed.get('DROP_time')
    try:
        timex = profile.get('timex', [])
        temp2 = profile.get('temp2', [])
        ti = list(profile.get('timeindex', []))
        if len(ti) > 6 and timex and len(temp2) == len(timex):
            charge = ti[0] if ti[0] > -1 else 0
            if charge_bt is None and ti[0] > -1:
                charge_bt = temp2[charge]
            if fcs is None and ti[2] > 0:
                fcs = timex[ti[2]] - timex[charge]
            if drop_time is None and ti[6] > 0:
                drop_time = timex[ti[6]] - timex[charge]
            if drop_bt is None and ti[6] > 0:
                drop_bt = temp2[ti[6]]
    except Exception as e: # pylint: disable=broad-except
        _log.debug(e)
    meta['charge_bt'] = None if charge_bt is None else float(charge_bt)
    meta['fcs'] = None if not fcs else float(fcs)
    meta['drop_bt'] = None if drop_bt is None else float(drop_bt)
    meta['drop_time'] = None if not drop_time else float(drop_time)
    meta['dev'] = (meta['drop_time'] - meta['fcs']) if meta['drop_time'] and meta['fcs'] else None
    return meta

def curve_points(profile:dict[str, Any], max_points:int = 400) -> dict[str, list[float]]:
    """Thinned BT/ET curves between CHARGE and DROP for the preview (time in seconds after CHARGE)."""
    try:
        timex = list(profile.get('timex', []))
        bt = list(profile.get('temp2', []))
        et = list(profile.get('temp1', []))
        ti = list(profile.get('timeindex', []))
        if not timex or len(bt) != len(timex):
            return {'t': [], 'bt': [], 'et': []}
        start = ti[0] if len(ti) > 0 and ti[0] > -1 else 0
        end = ti[6] if len(ti) > 6 and ti[6] > start else len(timex) - 1
        step = max(1, (end - start + 1) // max_points)
        idx = list(range(start, end + 1, step))
        return {'t': [float(timex[i] - timex[start]) for i in idx], 'bt': [float(bt[i]) for i in idx],
            'et': [float(et[i]) for i in idx] if len(et) == len(timex) else []}
    except Exception as e: # pylint: disable=broad-except
        _log.debug(e)
        return {'t': [], 'bt': [], 'et': []}


class FileIndex:
    """FUGO tags and cached key data of the .alog files, stored as JSON next to Artisan's settings."""

    def __init__(self, path:str) -> None:
        self.path = path
        self.data:dict[str, Any] = {'version': 1, 'folders': [], 'origins': [], 'files': {}, 'order': {BACKGROUND: [], RECORD: []},
            'cache': {}, 'mode': 'pos', 'theme': True}
        self.load()

    # -- persistence -------------------------------------------------------------

    def load(self) -> None:
        try:
            if os.path.isfile(self.path):
                with open(self.path, encoding='utf-8') as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    self.data.update(loaded)
                    self.data.setdefault('order', {})
                    for kind in (BACKGROUND, RECORD):
                        self.data['order'].setdefault(kind, [])
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)

    def save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(self.data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except Exception as e: # pylint: disable=broad-except
            _log.exception(e)

    # -- folders -------------------------------------------------------------------

    def folders(self) -> list[str]:
        return [f for f in self.data['folders'] if os.path.isdir(f)]

    def add_folder(self, folder:str) -> None:
        if folder and os.path.isdir(folder) and norm(folder) not in [norm(f) for f in self.data['folders']]:
            self.data['folders'].append(os.path.abspath(folder))

    def remove_folder(self, folder:str) -> None:
        self.data['folders'] = [f for f in self.data['folders'] if norm(f) != norm(folder)]

    def scan(self) -> list[str]:
        """All .alog files in the registered folders (and their sub folders)."""
        found:dict[str, str] = {}
        for folder in self.folders():
            base_depth = os.path.abspath(folder).count(os.sep)
            for root, dirs, files in os.walk(folder):
                if os.path.abspath(root).count(os.sep) - base_depth >= MAX_DEPTH:
                    dirs[:] = []
                for name in files:
                    if name.lower().endswith('.alog'):
                        full = os.path.join(root, name)
                        found.setdefault(norm(full), full)
        return sorted(found.values())

    # -- cached key data -------------------------------------------------------------

    def cached_meta(self, path:str) -> dict[str, Any]|None:
        entry = self.data['cache'].get(norm(path))
        try:
            st = os.stat(path)
        except OSError:
            return None
        if isinstance(entry, dict) and entry.get('mtime') == st.st_mtime and entry.get('size') == st.st_size:
            meta = entry.get('meta')
            return meta if isinstance(meta, dict) else None
        return None

    def store_meta(self, path:str, meta:dict[str, Any]) -> None:
        try:
            st = os.stat(path)
            self.data['cache'][norm(path)] = {'mtime': st.st_mtime, 'size': st.st_size, 'meta': meta}
        except OSError:
            pass

    # -- tags --------------------------------------------------------------------------

    def tags(self, path:str) -> dict[str, Any]:
        entry = self.data['files'].get(norm(path))
        return entry if isinstance(entry, dict) else {}

    def _edit(self, path:str) -> dict[str, Any]:
        return self.data['files'].setdefault(norm(path), {})  # type: ignore[no-any-return]

    @staticmethod
    def _parsed(path:str) -> dict[str, Any]:
        return parse_name(os.path.splitext(os.path.basename(path))[0]) or {}

    def origin(self, path:str) -> str:
        """Country of a file: tagged by hand, else read from a file name following the naming scheme."""
        return str(self.tags(path).get('origin') or self._parsed(path).get('country') or UNTAGGED)

    def region(self, path:str) -> str:
        return str(self.tags(path).get('region') or self._parsed(path).get('region') or NO_REGION)

    def set_region(self, path:str, region:str|None) -> None:
        if region and region != NO_REGION:
            self._edit(path)['region'] = region
        else:
            self._edit(path).pop('region', None)

    def set_origin(self, path:str, origin:str|None) -> None:
        if origin and origin != UNTAGGED:
            self._edit(path)['origin'] = origin
            self.add_origin(origin)
        else:
            self._edit(path).pop('origin', None)

    def origins(self) -> list[str]:
        """Countries offered as quick buttons: the order set by hand, then the countries of the bean list."""
        own = list(self.data['origins'])
        return own + [c for c in countries() if c not in own and c not in self.data.get('hidden_origins', [])]

    def add_origin(self, origin:str) -> None:
        origin = origin.strip()
        if origin in self.data.get('hidden_origins', []):
            self.data['hidden_origins'].remove(origin)
        if origin and origin != UNTAGGED and origin not in self.origins():
            self.data['origins'] = self.origins() + [origin]

    def remove_origin(self, origin:str) -> None:
        """Removes an origin button; files tagged with it become untagged."""
        self.data['origins'] = [o for o in self.data['origins'] if o != origin]
        if origin in countries():
            self.data.setdefault('hidden_origins', []).append(origin)
        for entry in self.data['files'].values():
            if isinstance(entry, dict) and entry.get('origin') == origin:
                entry.pop('origin', None)

    def move_origin(self, origin:str, delta:int) -> None:
        self.data['origins'] = self.origins() # from now on the order is the one set by hand
        items = self.data['origins']
        if origin in items:
            i = items.index(origin)
            j = max(0, min(len(items) - 1, i + delta))
            items.insert(j, items.pop(i))

    def favourite(self, path:str) -> bool:
        return bool(self.tags(path).get('favourite'))

    def set_favourite(self, path:str, value:bool) -> None:
        if value:
            self._edit(path)['favourite'] = True
        else:
            self._edit(path).pop('favourite', None)

    def kind(self, path:str) -> str:
        kind = self.tags(path).get('kind')
        return kind if kind in (BACKGROUND, RECORD) else guess_kind(path)

    def set_kind(self, path:str, kind:str) -> None:
        self._edit(path)['kind'] = kind

    def kg(self, path:str, meta:dict[str, Any]|None) -> float|None:
        """Weight of a file: set by hand, else the green weight of the profile, else taken from the file name."""
        override = self.tags(path).get('kg')
        if isinstance(override, (int, float)) and override > 0:
            return float(override)
        named = self._parsed(path).get('kg')   # a file named by the scheme says for which weight the curve is
        if isinstance(named, (int, float)) and named > 0:
            return float(named)
        if meta is not None and isinstance(meta.get('kg'), (int, float)) and meta['kg'] > 0:
            return float(meta['kg'])
        return kg_from_name(os.path.basename(path))

    def set_kg(self, path:str, kg:float|None) -> None:
        if kg and kg > 0:
            self._edit(path)['kg'] = float(kg)
        else:
            self._edit(path).pop('kg', None)

    # -- manual order ------------------------------------------------------------------------

    def ordered(self, kind:str, paths:list[str]) -> list[str]:
        """paths in the order set by hand; files without a position follow in the given order."""
        rank = {p: i for i, p in enumerate(self.data['order'].get(kind, []))}
        known = sorted((p for p in paths if norm(p) in rank), key=lambda p: rank[norm(p)])
        return known + [p for p in paths if norm(p) not in rank]

    def move(self, kind:str, shown:list[str], path:str, delta:int) -> list[str]:
        """Moves path by delta positions within the list shown. Returns the new order of that list."""
        shown = list(shown)
        if path not in shown:
            return shown
        i = shown.index(path)
        j = max(0, min(len(shown) - 1, i + delta))
        if i == j:
            return shown
        shown.insert(j, shown.pop(i))
        # the shown files take, in their new order, the positions they held before; all others keep theirs
        order:list[str] = list(self.data['order'].get(kind, []))
        for p in shown:
            if norm(p) not in order:
                order.append(norm(p))
        shown_norm = [norm(p) for p in shown]
        slots = sorted(order.index(p) for p in shown_norm)
        for slot, p in zip(slots, shown_norm, strict=True):
            order[slot] = p
        self.data['order'][kind] = order
        return shown

    # -- file operations (the index follows the file) -------------------------------------------

    def _retarget(self, old:str, new:str) -> None:
        old_n, new_n = norm(old), norm(new)
        for section in ('files', 'cache'):
            if old_n in self.data[section]:
                self.data[section][new_n] = self.data[section].pop(old_n)
        for kind in (BACKGROUND, RECORD):
            self.data['order'][kind] = [new_n if p == old_n else p for p in self.data['order'].get(kind, [])]

    def rename(self, path:str, new_name:str) -> str:
        new_name = new_name.strip()
        if not new_name:
            raise ValueError('檔名不能是空白')
        if any(ch in new_name for ch in '\\/:*?"<>|'):
            raise ValueError('檔名不能包含 \\ / : * ? " < > |')
        if not new_name.lower().endswith('.alog'):
            new_name += '.alog'
        target = os.path.join(os.path.dirname(path), new_name)
        if norm(target) == norm(path):
            return path
        if os.path.exists(target):
            raise FileExistsError(f'已經有同名的檔案：{new_name}')
        kind = self.kind(path)
        os.rename(path, target)
        self._retarget(path, target)
        self.set_kind(target, kind) # renaming must not move a file to the other tab
        return target

    def move_file(self, path:str, folder:str) -> str:
        target = os.path.join(folder, os.path.basename(path))
        if norm(target) == norm(path):
            return path
        if os.path.exists(target):
            raise FileExistsError(f'目的資料夾已經有同名的檔案：{os.path.basename(path)}')
        shutil.move(path, target)
        self._retarget(path, target)
        return target

    def forget(self, path:str) -> None:
        """Drops everything known about a (deleted) file."""
        p = norm(path)
        self.data['files'].pop(p, None)
        self.data['cache'].pop(p, None)
        for kind in (BACKGROUND, RECORD):
            self.data['order'][kind] = [q for q in self.data['order'].get(kind, []) if q != p]

    # -- renaming in batches, with undo --------------------------------------------------------

    def rename_batch(self, pairs:list[tuple[str, str]]) -> tuple[list[tuple[str, str]], list[str]]:
        """Renames files (path, new name). Returns the (old path, new path) done and the error texts.
        The batch is logged so that undo_last_rename() can take it back."""
        done:list[tuple[str, str]] = []
        errors:list[str] = []
        for path, new_name in pairs:
            try:
                new = self.rename(path, new_name)
                if norm(new) != norm(path):
                    done.append((path, new))
            except Exception as e: # pylint: disable=broad-except
                errors.append(f'{os.path.basename(path)}：{e}')
        if done:
            self.data.setdefault('rename_log', []).append([[old, new] for old, new in done])
            self.data['rename_log'] = self.data['rename_log'][-20:]
        return done, errors

    def last_rename(self) -> list[tuple[str, str]]:
        log = self.data.get('rename_log', [])
        return [(old, new) for old, new in log[-1]] if log else []

    def undo_last_rename(self) -> tuple[list[tuple[str, str]], list[str]]:
        """Gives the files of the last batch their former names back. Returns (new path, old path) done and errors."""
        batch = self.last_rename()
        done:list[tuple[str, str]] = []
        errors:list[str] = []
        for old, new in batch:
            try:
                if os.path.isfile(new):
                    self.rename(new, os.path.basename(old))
                    done.append((new, old))
                else:
                    errors.append(f'{os.path.basename(new)}：找不到檔案')
            except Exception as e: # pylint: disable=broad-except
                errors.append(f'{os.path.basename(new)}：{e}')
        if batch:
            self.data['rename_log'].pop()
        return done, errors
